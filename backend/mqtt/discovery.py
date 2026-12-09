# Smart Home Health
# Copyright (C) 2026 John Carty
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
MQTT Discovery - Home Assistant MQTT Discovery functionality

Multi-patient: one sensor entity per enabled vital per patient.
State topic: { base_topic }/patient/{ patient_id }/state with JSON { spo2, bpm, perfusion, ... }.
Device and entity names use the patient's name (e.g. "john"), not "Patient 1".
"""
import json
import logging
import re
from typing import Dict, Any, Optional, List, Tuple
from .settings import get_mqtt_settings, get_patients_with_mqtt_enabled, schedule_details_topic

logger = logging.getLogger('mqtt.discovery')

# HA renders these against the same opt-in snapshot for both new and existing hubs.
_SCHEDULE_FORMAT = r"""
{%- set groups = [('Late', value_json.late), ('Due now', value_json.due_now), ('Upcoming', value_json.upcoming)] -%}
{%- macro line(label, item, suffix='', compact=false) -%}
  {%- set due = (as_timestamp(item.due_at) | timestamp_custom('%b %-d, %Y %-I:%M %p %Z')) if item.due_at is defined else item.due_date -%}
  {%- set start = label ~ ' · ' ~ item.category ~ ' · ' -%}
  {%- set end = ' — due ' ~ due ~ suffix -%}
  {%- set name = item.name | truncate(255 - start|length - end|length, true, '…', 0) if compact else item.name -%}
  {{- start ~ name ~ end -}}
{%- endmacro -%}
{%- set details -%}
  {%- for label, items in groups if items -%}
    {%- for item in items -%}
      {{- line(label, item) ~ '\n' -}}
    {%- endfor -%}
  {%- else -%}No outstanding care{%- endfor -%}
{%- endset -%}
"""

SCHEDULE_STATE_TEMPLATE = _SCHEDULE_FORMAT + r"""
{%- set summary = details|trim|replace('\n', ' | ') -%}
{%- if summary|length <= 255 -%}
  {{- summary -}}
{%- else -%}
  {%- set total = value_json.late|length + value_json.due_now|length + value_json.upcoming|length -%}
  {%- for label, items in groups if items -%}
    {%- if loop.first -%}
      {{- line(label, items[0], ' (+' ~ (total - 1) ~ ' more)' if total > 1 else '', compact=true) -}}
    {%- endif -%}
  {%- endfor -%}
{%- endif -%}
"""

SCHEDULE_ATTRIBUTES_TEMPLATE = _SCHEDULE_FORMAT + """
{{- dict(value_json, details=details|trim, reminder_alerts=value_json.get('reminder_alerts', [])) | to_json -}}
"""

# Section key -> (value_template, unit_of_measurement, display_name, sensor_type) for discovery.
# sensor_type is "sensor" for measurements, "binary_sensor" for alarms.
# Sections with get/both permission get one sensor each; state_topic is same for all (combined JSON).
# blood_pressure and nutrition are special-cased in the loop.
SECTION_DISCOVERY: Dict[str, Tuple[str, str, str, str]] = {
    "schedule_details": (SCHEDULE_STATE_TEMPLATE, "", "Schedule details", "sensor"),
    "spo2": ("{{ value_json.spo2 }}", "%", "SpO₂", "sensor"),
    "bpm": ("{{ value_json.bpm }}", "BPM", "Heart Rate", "sensor"),
    "heart_rate": ("{{ value_json.bpm }}", "BPM", "Heart Rate", "sensor"),
    "perfusion": ("{{ value_json.perfusion }}", "PI", "Perfusion", "sensor"),
    "temperature": ("{{ value_json.body_temp | default(value_json.skin_temp) }}", "°F", "Temperature", "sensor"),
    "blood_pressure": ("{{ value_json.map_bp | default(value_json.systolic_bp) }}", "mmHg", "Blood Pressure", "sensor"),
    # "lb" (not "lbs"): the HA weight device_class only accepts lb, and gets
    # us unit conversion + long-term statistics.
    "weight": ("{{ value_json.weight }}", "lb", "Weight", "sensor"),
    "bathroom": ("{{ value_json.bathroom }}", "", "Bathroom Activity", "sensor"),
    "spo2_alarm": ("{{ value_json.spo2_alarm }}", "", "SpO₂ Alarm", "binary_sensor"),
    "bpm_alarm": ("{{ value_json.bpm_alarm }}", "", "Heart Rate Alarm", "binary_sensor"),
    "alarm1": ("{{ value_json.alarm1 }}", "", "GPIO Alarm 1", "binary_sensor"),
    "alarm2": ("{{ value_json.alarm2 }}", "", "GPIO Alarm 2", "binary_sensor"),
}

# Sections whose value is categorical text, not a numeric measurement — these
# must NOT get state_class=measurement (HA would mark them Unavailable).
TEXT_SECTIONS = {"bathroom"}

# HA device_class per section, only where the section's published unit is one
# the class accepts (a mismatched unit makes HA reject the entity). SpO₂/BPM/
# perfusion have no fitting HA class and stay classless on purpose.
SECTION_DEVICE_CLASS = {
    "temperature": "temperature",  # °F accepted
    "weight": "weight",            # lb accepted
    "blood_pressure": "pressure",  # mmHg accepted
}
# Water nutrition sensors publish mL, which the volume class accepts. The
# calorie sensors stay classless (kcal support for the energy class varies
# with HA version).
NUTRITION_DEVICE_CLASS = {"water_last": "volume", "water_intake": "volume",
                          "water_target": "volume"}

# Blood pressure: three sensors per patient (systolic, diastolic, MAP) on same state_topic
BLOOD_PRESSURE_SENSORS: List[Tuple[str, str, str]] = [
    ("{{ value_json.systolic_bp }}", "mmHg", "Blood Pressure Systolic"),
    ("{{ value_json.diastolic_bp }}", "mmHg", "Blood Pressure Diastolic"),
    ("{{ value_json.map_bp }}", "mmHg", "Blood Pressure MAP"),
]

# Nutrition: calorie + water sensors per patient on the same combined state_topic.
# Last given feed, today's running total, and the daily goal (kcal / mL).
NUTRITION_SENSORS: List[Tuple[str, str, str, str]] = [
    ("{{ value_json.calories_last }}", "kcal", "Calories Last", "calories_last"),
    ("{{ value_json.calories_intake }}", "kcal", "Calories Today", "calories_intake"),
    ("{{ value_json.calories_target }}", "kcal", "Calories Goal", "calories_target"),
    ("{{ value_json.water_last }}", "mL", "Water Last", "water_last"),
    ("{{ value_json.water_intake }}", "mL", "Water Today", "water_intake"),
    ("{{ value_json.water_target }}", "mL", "Water Goal", "water_target"),
]

# Badge-count sections: each expands into two sensors (due now + late). Values
# are integers published into the combined state by MQTTModule. Keyed by the
# section id used in the per-patient MQTT config.
# Entries: (value_template, display_name, state_key_suffix)
BADGE_SENSORS: Dict[str, List[Tuple[str, str, str]]] = {
    "meds_counts": [
        ("{{ value_json.meds_due_now }}", "Medications Due Now", "meds_due_now"),
        ("{{ value_json.meds_late }}", "Medications Late", "meds_late"),
    ],
    "nutrition_counts": [
        ("{{ value_json.nutrition_due_now }}", "Nutrition Due Now", "nutrition_due_now"),
        ("{{ value_json.nutrition_late }}", "Nutrition Late", "nutrition_late"),
    ],
    "care_task_counts": [
        ("{{ value_json.care_tasks_due_now }}", "Care Tasks Due Now", "care_tasks_due_now"),
        ("{{ value_json.care_tasks_late }}", "Care Tasks Late", "care_tasks_late"),
    ],
    "equipment_counts": [
        ("{{ value_json.equipment_due_now }}", "Equipment Due Now", "equipment_due_now"),
        ("{{ value_json.equipment_late }}", "Equipment Late", "equipment_late"),
    ],
}


# Entities an older build published that the current one does not: blood
# pressure used to be one sensor before it expanded into systolic/diastolic/MAP.
# Kept so un-discovery still prunes them; never planned for publishing.
_LEGACY_ENTITIES: List[Tuple[str, str, str, str]] = [
    ("blood_pressure", "sensor", "blood_pressure", "Blood Pressure"),
]

_BP_COMPONENTS = ("systolic", "diastolic", "map")


def entity_plan(sections: Dict[str, str]) -> List[Tuple[str, str, str, str]]:
    """
    (section_key, sensor_type, entity_suffix, display_name) for every entity
    the given section permissions would publish, in publish order.

    This is the same expansion the publish loop below performs — one sensor per
    shared section, except blood pressure (3), nutrition (6) and the badge
    counts (2 each). Callers that need to say how many entities a config
    produces read it from here rather than counting sections.
    """
    plan: List[Tuple[str, str, str, str]] = []
    for section_key, perm in (sections or {}).items():
        if perm not in ("get", "both"):
            continue
        if section_key == "blood_pressure":
            for component, (_tpl, _unit, display_name) in zip(_BP_COMPONENTS, BLOOD_PRESSURE_SENSORS):
                plan.append((section_key, "sensor", f"blood_pressure_{component}", display_name))
            continue
        if section_key == "nutrition":
            for _tpl, _unit, display_name, suffix in NUTRITION_SENSORS:
                plan.append((section_key, "sensor", f"nutrition_{suffix}", display_name))
            continue
        if section_key in BADGE_SENSORS:
            for _tpl, display_name, suffix in BADGE_SENSORS[section_key]:
                plan.append((section_key, "sensor", suffix, display_name))
            continue
        config = SECTION_DISCOVERY.get(section_key)
        if not config:
            continue
        _tpl, _unit, display_name, sensor_type = config
        plan.append((section_key, sensor_type,
                     section_key.replace(" ", "_").lower(), display_name))
    return plan


def _all_section_entities() -> List[Tuple[str, str, str, str]]:
    """
    Every (section_key, sensor_type, entity_suffix, display_name) this module
    can ever publish for a patient — the inventory un-discovery prunes against.
    """
    every_section = {
        key: "get" for key in
        (set(SECTION_DISCOVERY) | set(BADGE_SENSORS) | {"nutrition"})
    }
    return entity_plan(every_section) + _LEGACY_ENTITIES


def _entity_id(device_ident, patient_id, suffix):
    # Named care data must have its own discovery topic even for same-name patients.
    if suffix == "schedule_details":
        return f"shh_patient_{patient_id}_schedule_details"
    return f"{device_ident}_{suffix}"


def _remove_entity(mqtt_client, discovery_prefix: str, sensor_type: str,
                   sensor_id: str) -> None:
    """Publish an empty retained config — HA deletes the entity on receipt."""
    try:
        mqtt_client.publish(f"{discovery_prefix}/{sensor_type}/{sensor_id}/config",
                            "", retain=True)
    except Exception as e:
        logger.error(f"Error removing discovery for {sensor_id}: {e}")


def remove_mqtt_discovery_for_patient(mqtt_client, patient_id: int,
                                      patient_name: str,
                                      reader_ids: Optional[List[int]] = None) -> None:
    """
    Delete every HA entity this module could have published for a patient
    (all sections + reader availability). Used when the patient's MQTT is
    disabled so entities don't linger as stuck "Unknown".
    """
    if not mqtt_client or not mqtt_client.is_connected():
        logger.warning("MQTT client not available for discovery removal")
        return
    discovery_prefix = "homeassistant"
    device_ident = _safe_device_id(patient_name, patient_id)
    for _section, sensor_type, suffix, _name in _all_section_entities():
        _remove_entity(mqtt_client, discovery_prefix, sensor_type,
                       _entity_id(device_ident, patient_id, suffix))
    for reader_id in reader_ids or []:
        _remove_entity(mqtt_client, discovery_prefix, "binary_sensor",
                       f"{device_ident}_reader_{reader_id}")
    logger.info(f"Removed MQTT discovery entities for patient {patient_id}")


def _safe_device_id(name: str, patient_id: int) -> str:
    """HA-friendly device identifier: lowercase alphanumeric + underscores, fallback to patient id."""
    if not name:
        return f"shh_patient_{patient_id}"
    safe = re.sub(r"[^a-z0-9]+", "_", name.lower().strip()).strip("_")
    return f"shh_{safe}" if safe else f"shh_patient_{patient_id}"


def _publish_discovery(
    mqtt_client, discovery_prefix: str, sensor_type: str,
    sensor_id: str, uniq_id: str, name: str,
    state_topic: str, val_tpl: str, unit: str,
    device_info: dict, **extra,
) -> int:
    """Publish a single discovery message. Returns 1 on success, 0 on failure."""
    config = {
        "uniq_id": uniq_id,
        "name": name,
        "stat_t": state_topic,
        "val_tpl": val_tpl,
        "json_attr_t": state_topic,
        "avty_t": f"{state_topic.rsplit('/patient/', 1)[0]}/availability",
        "dev": device_info,
        **extra,
    }
    # A None in extra deletes the default (e.g. reader sensors publish a bare
    # string, not the patient JSON, so json_attr_t must go).
    config = {k: v for k, v in config.items() if v is not None}
    if unit:
        config["unit_of_meas"] = unit
    discovery_topic = f"{discovery_prefix}/{sensor_type}/{sensor_id}/config"
    try:
        result = mqtt_client.publish(discovery_topic, json.dumps(config), retain=True)
        if result.rc == 0:
            logger.info(f"Sent MQTT Discovery for {name} to {discovery_topic}")
            return 1
        else:
            logger.error(f"Failed to send discovery for {sensor_id}: rc={result.rc}")
            return 0
    except Exception as e:
        logger.error(f"Error sending discovery for {sensor_id}: {e}")
        return 0


def send_mqtt_discovery(mqtt_client, patient_id: Optional[int] = None) -> bool:
    """
    Send MQTT Discovery messages to Home Assistant.

    When patient_id is set, send discovery only for that patient.
    When patient_id is None, send discovery for all patients with MQTT enabled.
    Uses patient name (e.g. "john") for device/entity names, not "Patient #".
    Sends one sensor per enabled section (SpO₂, Heart Rate, Perfusion, Temperature, Blood Pressure)
    that has get or both permission.

    Args:
        mqtt_client: The connected MQTT client
        patient_id: If set, only this patient; else all enabled patients

    Returns:
        bool: True if at least one discovery message was sent successfully
    """
    if not mqtt_client or not mqtt_client.is_connected():
        logger.error("MQTT client not available for discovery")
        return False

    settings = get_mqtt_settings()
    if not settings['enabled']:
        logger.warning("MQTT disabled, skipping discovery")
        return False

    base_topic = settings.get('base_topic', 'shh')

    patients: List[Dict[str, Any]] = get_patients_with_mqtt_enabled()
    if patient_id is not None:
        patients = [p for p in patients if p["patient_id"] == patient_id]
    if not patients:
        logger.info("No patients with MQTT enabled for discovery")
        return False

    discovery_prefix = "homeassistant"
    success_count = 0

    for entry in patients:
        pid = entry["patient_id"]
        name = entry.get("patient_name") or ""
        patient_name = name or f"Care profile {pid}"
        sections = (entry.get("settings") or {}).get("sections") or {}
        state_topic = f"{base_topic}/patient/{pid}/state"
        device_ident = _safe_device_id(name, pid)
        device_info = {
            "identifiers": [device_ident],
            "name": patient_name,
            "mf": "Smart Home Health",
            "mdl": "Smart Healthcare Hub",
        }
        # Land the device in the patient's HA room automatically.
        if entry.get("care_area"):
            device_info["sa"] = entry["care_area"]

        # One sensor per section that allows get or both.
        # blood_pressure → three sensors (systolic, diastolic, MAP).
        # nutrition → six sensors (water/calories intake, scheduled, target).
        for section_key, perm in sections.items():
            if perm not in ("get", "both"):
                continue

            # --- Blood pressure: expand to three sensors ---
            if section_key == "blood_pressure":
                for idx, (val_tpl, unit, display_name) in enumerate(BLOOD_PRESSURE_SENSORS):
                    safe_section = f"blood_pressure_{['systolic', 'diastolic', 'map'][idx]}"
                    success_count += _publish_discovery(
                        mqtt_client, discovery_prefix, "sensor",
                        f"{device_ident}_{safe_section}",
                        f"{base_topic}_patient_{pid}_{safe_section}",
                        f"{patient_name} {display_name}",
                        state_topic, val_tpl, unit, device_info,
                        stat_cla="measurement", dev_cla="pressure",
                    )
                continue

            # --- Nutrition: expand to six sensors ---
            if section_key == "nutrition":
                for val_tpl, unit, display_name, suffix in NUTRITION_SENSORS:
                    safe_section = f"nutrition_{suffix}"
                    extra = {"stat_cla": "measurement"}
                    if suffix in NUTRITION_DEVICE_CLASS:
                        extra["dev_cla"] = NUTRITION_DEVICE_CLASS[suffix]
                    success_count += _publish_discovery(
                        mqtt_client, discovery_prefix, "sensor",
                        f"{device_ident}_{safe_section}",
                        f"{base_topic}_patient_{pid}_{safe_section}",
                        f"{patient_name} {display_name}",
                        state_topic, val_tpl, unit, device_info,
                        **extra,
                    )
                continue

            # --- Badge counts: expand to two sensors (due now + late) ---
            if section_key in BADGE_SENSORS:
                for val_tpl, display_name, suffix in BADGE_SENSORS[section_key]:
                    success_count += _publish_discovery(
                        mqtt_client, discovery_prefix, "sensor",
                        f"{device_ident}_{suffix}",
                        f"{base_topic}_patient_{pid}_{suffix}",
                        f"{patient_name} {display_name}",
                        state_topic, val_tpl, "", device_info,
                        stat_cla="measurement",
                    )
                continue

            # --- Standard and alarm sections ---
            section_config = SECTION_DISCOVERY.get(section_key)
            if not section_config:
                logger.warning(f"Unknown MQTT section '{section_key}' for patient {pid}, skipping")
                continue
            val_tpl, unit, display_name, sensor_type = section_config
            safe_section = section_key.replace(" ", "_").lower()

            section_topic = state_topic
            extra = {}
            if section_key == "schedule_details":
                section_topic = schedule_details_topic(base_topic, pid, entry.get("settings") or {})
                extra.update(exp_aft=180, qos=1, avty_t=f"{base_topic}/availability",
                             json_attr_tpl=SCHEDULE_ATTRIBUTES_TEMPLATE)
            elif sensor_type == "binary_sensor":
                extra["pl_on"] = "ON"
                extra["pl_off"] = "OFF"
                extra["dev_cla"] = "problem"
            elif section_key not in TEXT_SECTIONS:
                # state_class=measurement requires a numeric state; categorical
                # text sensors (e.g. bathroom: urine/bowel/both) must omit it or
                # HA marks them Unavailable on a non-numeric value.
                extra["stat_cla"] = "measurement"
                if section_key in SECTION_DEVICE_CLASS:
                    extra["dev_cla"] = SECTION_DEVICE_CLASS[section_key]

            success_count += _publish_discovery(
                mqtt_client, discovery_prefix, sensor_type,
                _entity_id(device_ident, pid, safe_section),
                f"{base_topic}_patient_{pid}_{safe_section}",
                f"{patient_name} {display_name}",
                section_topic, val_tpl, unit, device_info,
                **extra,
            )

        # --- Un-discovery: delete entities for sections that are off, so a
        # toggled-off section doesn't linger in HA as a stuck "Unknown" entity
        # (its discovery config is retained on the broker otherwise). ---
        for section_key, sensor_type, suffix, _name in _all_section_entities():
            if sections.get(section_key) in ("get", "both"):
                continue
            _remove_entity(mqtt_client, discovery_prefix, sensor_type,
                           _entity_id(device_ident, pid, suffix))

        # --- Reader connectivity: one binary sensor per active reader, on its
        # own retained availability topic (published by the reader WS path) so
        # HA can tell "device offline" from "value stale". ---
        for reader in entry.get("readers") or []:
            reader_label = reader.get("name") or f"Reader {reader['id']}"
            success_count += _publish_discovery(
                mqtt_client, discovery_prefix, "binary_sensor",
                f"{device_ident}_reader_{reader['id']}",
                f"{base_topic}_reader_{reader['id']}_online",
                f"{patient_name} {reader_label} Online",
                f"{base_topic}/reader/{reader['id']}/availability",
                "{{ value }}", "", device_info,
                pl_on="online", pl_off="offline", dev_cla="connectivity",
                avty_t=f"{base_topic}/availability", json_attr_t=None,
            )

    logger.info(f"Sent {success_count} MQTT Discovery messages (per-vital per patient)")
    return success_count > 0
