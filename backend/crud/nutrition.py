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
from crud.reminder_windows import new_reminder_window
from sqlalchemy.orm import Session
from sqlalchemy import desc, and_, func
from datetime import datetime, date, timedelta, timezone
from typing import List, Optional
from utils.datetime_utils import utc_now, local_day_range_utc
from schemas.nutrition_intake import NutritionIntake
from schemas.patient import Patient
from nutrition_vocab import (
    to_ml, consistency_for_bristol, bristol_for_consistency,
    location_from_flags, flags_for_location,
)
import logging
import asyncio
import uuid

logger = logging.getLogger(__name__)

def _get_event_bus():
    """Get the event bus instance from main module."""
    try:
        from main import get_modules
        modules = get_modules()
        return modules.get("event_bus")
    except Exception as e:
        logger.error(f"Failed to get event bus: {e}")
        return None

def _publish_event_async(event):
    """Helper to publish event to event bus from sync code."""
    try:
        event_bus = _get_event_bus()
        if event_bus:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.create_task(event_bus.publish(event))
            else:
                loop.run_until_complete(event_bus.publish(event))
        else:
            logger.warning("Event bus not available for publishing")
    except Exception as e:
        logger.error(f"Failed to publish event: {e}")

def _publish_nutrition_mqtt(db: Session, patient_id: int):
    """Publish nutrition dashboard data to MQTT"""
    try:
        from events import NutritionSensorUpdate, EventSource
        
        # Get dashboard data
        dashboard_data = _get_nutrition_dashboard_data(db, patient_id)
        
        # Publish WATER intake (actual consumed)
        water_intake_event = NutritionSensorUpdate(
            sensor_type="nutrition_water_intake",
            value=dashboard_data["total_water_ml"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(water_intake_event)
        
        # Publish WATER scheduled (expected progress)
        water_scheduled_event = NutritionSensorUpdate(
            sensor_type="nutrition_water_scheduled",
            value=dashboard_data["scheduled_water_ml"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "scheduled_feedings_past": dashboard_data["scheduled_feedings_past"],
                "total_scheduled_feedings": dashboard_data["total_scheduled_feedings"],
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(water_scheduled_event)
        
        # Publish WATER target (daily limit)
        water_target_event = NutritionSensorUpdate(
            sensor_type="nutrition_water_target",
            value=dashboard_data["target_water_ml"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(water_target_event)
        
        # Publish CALORIES intake (actual consumed)
        calories_intake_event = NutritionSensorUpdate(
            sensor_type="nutrition_calories_intake",
            value=dashboard_data["total_calories"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "patient_id": patient_id,
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(calories_intake_event)
        
        # Publish CALORIES scheduled (expected progress)
        calories_scheduled_event = NutritionSensorUpdate(
            sensor_type="nutrition_calories_scheduled",
            value=dashboard_data["scheduled_calories"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "scheduled_feedings_past": dashboard_data["scheduled_feedings_past"],
                "total_scheduled_feedings": dashboard_data["total_scheduled_feedings"],
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(calories_scheduled_event)
        
        # Publish CALORIES target (daily limit)
        calories_target_event = NutritionSensorUpdate(
            sensor_type="nutrition_calories_target",
            value=dashboard_data["target_calories"],
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "patient_id": patient_id,
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(calories_target_event)

        logger.info(f"Published nutrition MQTT: {dashboard_data['total_calories']} cal, {dashboard_data['total_water_ml']} ml")
    except Exception as e:
        logger.error(f"Error publishing nutrition to MQTT: {e}")

def _publish_nutrition_scheduled_mqtt(db: Session, patient_id: int):
    """Publish only scheduled nutrition values (for hourly updates)"""
    try:
        from events import NutritionSensorUpdate, EventSource
        
        # Get dashboard data
        dashboard_data = _get_nutrition_dashboard_data(db, patient_id)
        
        # Publish WATER scheduled
        water_scheduled_event = NutritionSensorUpdate(
            sensor_type="nutrition_water_scheduled",
            value=dashboard_data["scheduled_water_ml"],
            timestamp=utc_now(),
            source=EventSource.SYSTEM,
            metadata={
                "scheduled_feedings_past": dashboard_data["scheduled_feedings_past"],
                "total_scheduled_feedings": dashboard_data["total_scheduled_feedings"],
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(water_scheduled_event)
        
        # Publish CALORIES scheduled
        calories_scheduled_event = NutritionSensorUpdate(
            sensor_type="nutrition_calories_scheduled",
            value=dashboard_data["scheduled_calories"],
            timestamp=utc_now(),
            source=EventSource.SYSTEM,
            metadata={
                "scheduled_feedings_past": dashboard_data["scheduled_feedings_past"],
                "total_scheduled_feedings": dashboard_data["total_scheduled_feedings"],
                "day_start": dashboard_data["day_start"],
                "day_end": dashboard_data["day_end"]
            }
        )
        _publish_event_async(calories_scheduled_event)
        
        logger.info(f"Published nutrition scheduled MQTT: {dashboard_data['scheduled_calories']} cal, {dashboard_data['scheduled_water_ml']} ml")
    except Exception as e:
        logger.error(f"Error publishing nutrition scheduled to MQTT: {e}")

def _publish_nutrition_targets_mqtt(db: Session, patient_id: int):
    """Publish only nutrition targets (for settings changes)"""
    try:
        from events import NutritionSensorUpdate, EventSource
        from crud.settings import get_setting
        
        # Get targets
        target_calories_setting = get_setting(db, 'daily_calories')
        target_water_setting = get_setting(db, 'daily_water')
        target_calories = float(target_calories_setting) if target_calories_setting else 2000
        target_water = float(target_water_setting) if target_water_setting else 2000
        
        # Calculate day boundaries
        day_start_hour_setting = get_setting(db, 'day_start_hour')
        day_start_hour = int(day_start_hour_setting) if day_start_hour_setting else 7
        now = utc_now()
        if now.hour < day_start_hour:
            day_start = datetime(now.year, now.month, now.day, day_start_hour, 0, 0) - timedelta(days=1)
        else:
            day_start = datetime(now.year, now.month, now.day, day_start_hour, 0, 0)
        day_end = day_start + timedelta(days=1)
        
        # Publish WATER target
        water_target_event = NutritionSensorUpdate(
            sensor_type="nutrition_water_target",
            value=target_water,
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "day_start": day_start.isoformat(),
                "day_end": day_end.isoformat()
            }
        )
        _publish_event_async(water_target_event)
        
        # Publish CALORIES target
        calories_target_event = NutritionSensorUpdate(
            sensor_type="nutrition_calories_target",
            value=target_calories,
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={
                "patient_id": patient_id,
                "day_start": day_start.isoformat(),
                "day_end": day_end.isoformat()
            }
        )
        _publish_event_async(calories_target_event)

        logger.info(f"Published nutrition targets MQTT: {target_calories} cal, {target_water} ml")
    except Exception as e:
        logger.error(f"Error publishing nutrition targets to MQTT: {e}")

def _get_nutrition_dashboard_data(db: Session, patient_id: int) -> dict:
    """Get nutrition dashboard data for MQTT publishing"""
    from crud.settings import get_setting
    from models import CareTaskSchedule, CareTask
    from croniter import croniter
    import json
    
    # Get day_start_hour setting (default 7am)
    day_start_hour_setting = get_setting(db, 'day_start_hour')
    day_start_hour = int(day_start_hour_setting) if day_start_hour_setting else 7
    
    # Get daily targets
    target_calories_setting = get_setting(db, 'daily_calories')
    target_water_setting = get_setting(db, 'daily_water')
    target_calories = float(target_calories_setting) if target_calories_setting else 2000
    target_water = float(target_water_setting) if target_water_setting else 2000  # ml
    
    # Calculate the current "day" based on day_start_hour.
    # Keep tzinfo (now is tz-aware UTC) so later `now - day_start` and the
    # consumed_at comparisons don't mix naive/aware datetimes.
    now = utc_now()
    day_start = now.replace(hour=day_start_hour, minute=0, second=0, microsecond=0)
    if now.hour < day_start_hour:
        # Still in "yesterday"
        day_start -= timedelta(days=1)

    day_end = day_start + timedelta(days=1)
    
    # Get nutrition data for current "day"
    daily_intake = db.query(NutritionIntake).filter(
        NutritionIntake.patient_id == patient_id,
        NutritionIntake.consumed_at >= day_start,
        NutritionIntake.consumed_at < day_end
    ).all()
    
    # Calculate totals
    total_calories = sum(item.calories or 0 for item in daily_intake)
    total_water_ml = 0
    
    for intake in daily_intake:
        if intake.item_type in WATER_ITEM_TYPES:  # liquid + hydration (schedule completions)
            amount_ml = intake.amount
            # Convert units to ml
            unit = intake.amount_unit.lower()
            if unit in ['oz', 'ounces']:
                amount_ml = intake.amount * 29.5735
            elif unit in ['cup', 'cups']:
                amount_ml = intake.amount * 236.588
            elif unit in ['liter', 'liters', 'l']:
                amount_ml = intake.amount * 1000
            total_water_ml += amount_ml
    
    # Get scheduled nutrition tasks
    nutrition_schedules = db.query(CareTaskSchedule).join(CareTask).filter(
        CareTask.category_id == 1,
        CareTaskSchedule.active == True,
        CareTaskSchedule.patient_id == patient_id
    ).all()
    
    scheduled_feedings_past = 0
    total_scheduled_feedings = 0
    scheduled_calories_past = 0
    scheduled_water_past = 0
    
    for schedule in nutrition_schedules:
        schedule_times = []
        temp_cron = croniter(schedule.cron_expression, day_start - timedelta(seconds=1))
        while True:
            next_time = temp_cron.get_next(datetime)
            if next_time >= day_end:
                break
            schedule_times.append(next_time)
            total_scheduled_feedings += 1
        
        for scheduled_time in schedule_times:
            if scheduled_time <= now:
                scheduled_feedings_past += 1
                
                if schedule.notes:
                    try:
                        notes_data = json.loads(schedule.notes)
                        if 'nutrition' in notes_data:
                            nutrition_info = notes_data['nutrition']
                            if nutrition_info.get('calories'):
                                scheduled_calories_past += float(nutrition_info['calories'])
                            
                            if nutrition_info.get('item_type') == 'liquid':
                                amount = float(nutrition_info.get('amount', 0))
                                unit = nutrition_info.get('amount_unit', 'ml').lower()
                                amount_ml = amount
                                if unit in ['oz', 'ounces']:
                                    amount_ml = amount * 29.5735
                                elif unit in ['cup', 'cups']:
                                    amount_ml = amount * 236.588
                                elif unit in ['liter', 'liters', 'l']:
                                    amount_ml = amount * 1000
                                scheduled_water_past += amount_ml
                    except (json.JSONDecodeError, KeyError, ValueError) as e:
                        logger.warning(f"Failed to parse nutrition notes '{schedule.notes}': {e}")
    
    if total_scheduled_feedings == 0:
        time_elapsed = (now - day_start).total_seconds()
        day_duration = 24 * 3600
        time_proportion = min(time_elapsed / day_duration, 1.0)
        scheduled_calories_past = target_calories * time_proportion
        scheduled_water_past = target_water * time_proportion
    
    return {
        "total_calories": round(total_calories, 1),
        "total_water_ml": round(total_water_ml, 1),
        "target_calories": target_calories,
        "target_water_ml": target_water,
        "scheduled_calories": round(scheduled_calories_past, 1),
        "scheduled_water_ml": round(scheduled_water_past, 1),
        "scheduled_feedings_past": scheduled_feedings_past,
        "total_scheduled_feedings": total_scheduled_feedings,
        "day_start": day_start.isoformat(),
        "day_end": day_end.isoformat()
    }

# Intake types that count as water/fluid. 'hydration' is assigned when a
# hydration schedule is completed; 'liquid' is the manual IntakeModal type.
WATER_ITEM_TYPES = ('liquid', 'hydration')


def _intake_amount_to_ml(amount, unit) -> float:
    """Convert a liquid intake amount to ml (mirrors _get_nutrition_dashboard_data)."""
    if amount is None:
        return 0.0
    u = (unit or 'ml').lower()
    if u in ('oz', 'ounces'):
        return amount * 29.5735
    if u in ('cup', 'cups'):
        return amount * 236.588
    if u in ('liter', 'liters', 'l'):
        return amount * 1000
    return amount  # already ml (or unitless)


def get_patient_nutrition_mqtt_state(db: Session, patient_id: int) -> dict:
    """Calorie + water values for the per-patient MQTT combined state (HA):
    - calories_last / calories_intake (today's total) / calories_target (goal), kcal
    - water_last    / water_intake (today's total)    / water_target (goal),    ml
    The MQTT layer filters these by the patient's `sections` config.

    Self-contained (does not call _get_nutrition_dashboard_data, which mixes
    tz-aware/naive datetimes) and tz-aware throughout.
    """
    from crud.settings import get_setting

    # Daily goals: prefer the dedicated nutrition-goals module (active goal),
    # falling back to the legacy app-wide settings only if no goal is set.
    goal = get_current_nutrition_goal(db, patient_id)
    if goal is not None and goal.calories_target is not None:
        cal_target = float(goal.calories_target)
    else:
        cs = get_setting(db, 'daily_calories')
        cal_target = float(cs) if cs else 2000.0
    if goal is not None and goal.water_ml_target is not None:
        water_target = float(goal.water_ml_target)
    else:
        ws = get_setting(db, 'daily_water')
        water_target = float(ws) if ws else 2000.0

    # Current "day" window based on day_start_hour, keeping tzinfo (aware UTC).
    dsh_setting = get_setting(db, 'day_start_hour')
    day_start_hour = int(dsh_setting) if dsh_setting else 7
    now = utc_now()
    day_start = now.replace(hour=day_start_hour, minute=0, second=0, microsecond=0)
    if now.hour < day_start_hour:
        day_start -= timedelta(days=1)

    todays = (
        db.query(NutritionIntake)
        .filter(
            NutritionIntake.patient_id == patient_id,
            NutritionIntake.consumed_at >= day_start,
        )
        .all()
    )
    cal_today = sum(i.calories or 0 for i in todays)
    # Water = liquid + hydration item types (hydration is assigned when a
    # hydration *schedule* is completed) — matches get_nutrition_summary().
    water_today = sum(_intake_amount_to_ml(i.amount, i.amount_unit)
                      for i in todays if i.item_type in WATER_ITEM_TYPES)

    last_cal = (
        db.query(NutritionIntake)
        .filter(NutritionIntake.patient_id == patient_id, NutritionIntake.calories.isnot(None))
        .order_by(NutritionIntake.consumed_at.desc())
        .first()
    )
    last_liquid = (
        db.query(NutritionIntake)
        .filter(NutritionIntake.patient_id == patient_id,
                NutritionIntake.item_type.in_(WATER_ITEM_TYPES))
        .order_by(NutritionIntake.consumed_at.desc())
        .first()
    )

    out = {
        "calories_intake": round(cal_today),
        "calories_target": round(cal_target),
        "water_intake": round(water_today),
        "water_target": round(water_target),
    }
    if last_cal is not None and last_cal.calories is not None:
        out["calories_last"] = round(last_cal.calories)
    if last_liquid is not None and last_liquid.amount is not None:
        out["water_last"] = round(_intake_amount_to_ml(last_liquid.amount, last_liquid.amount_unit))
    return out

def _linked_intake_schedule(db, patient_id, schedule_id, scheduled_time):
    if schedule_id is None:
        return None
    schedule = db.query(NutritionSchedule).filter_by(id=schedule_id, patient_id=patient_id).first()
    if schedule is None:
        raise ValueError('The linked schedule does not belong to this care profile.')
    if scheduled_time is not None and schedule.schedule_type == 'diaper_check':
        raise ValueError('Record a dry check or diaper change from the scheduled check.')
    return schedule


def create_nutrition_intake(db: Session, intake_data: dict, patient_id: int = None) -> NutritionIntake:
    """Create a new nutrition intake record"""
    try:
        # Use provided patient_id or get active patient
        if not patient_id:
            active_patient = db.query(Patient).filter(Patient.is_active == True).first()
            if not active_patient:
                raise ValueError("No active care profile found")
            patient_id = active_patient.id
        
        _linked_intake_schedule(db, patient_id, intake_data.get('schedule_id'), intake_data.get('scheduled_time'))
        # Create the nutrition intake record
        nutrition_intake = NutritionIntake(
            patient_id=patient_id,
            care_task_log_id=intake_data.get('care_task_log_id'),
            schedule_id=intake_data.get('schedule_id'),
            scheduled_time=intake_data.get('scheduled_time'),
            event_group_id=intake_data.get('event_group_id') or str(uuid.uuid4()),
            item_id=intake_data.get('item_id'),
            item_name=intake_data['item_name'],
            item_type=intake_data['item_type'],
            amount=intake_data['amount'],
            amount_unit=intake_data['amount_unit'],
            feed_route=intake_data.get('feed_route'),
            rate_ml_per_hr=intake_data.get('rate_ml_per_hr'),
            duration_minutes=intake_data.get('duration_minutes'),
            calories=intake_data.get('calories'),
            protein_grams=intake_data.get('protein_grams'),
            carbs_grams=intake_data.get('carbs_grams'),
            fat_grams=intake_data.get('fat_grams'),
            fiber_grams=intake_data.get('fiber_grams'),
            sodium_mg=intake_data.get('sodium_mg'),
            consumed_at=intake_data.get('consumed_at') or utc_now(),
            meal_type=intake_data.get('meal_type'),
            notes=intake_data.get('notes'),
            recorded_by=intake_data.get('recorded_by'),
            created_at=utc_now(),
            updated_at=utc_now()
        )
        
        db.add(nutrition_intake)
        db.commit()
        db.refresh(nutrition_intake)
        
        logger.info(f"Created nutrition intake record: {nutrition_intake.id}")
        
        # Publish to MQTT
        _publish_nutrition_mqtt(db, patient_id)

        # Tell live dashboards to refetch the (patient-scoped) nutrition badge.
        try:
            from event_publisher import publish_due_counts_changed
            publish_due_counts_changed("nutrition", patient_id)
        except Exception as e:
            logger.error(f"Failed to publish nutrition due-count change: {e}")

        return nutrition_intake
        
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating nutrition intake: {str(e)}")
        raise

def create_nutrition_intake_event(
    db: Session,
    patient_id: int,
    items: List[dict],
    *,
    consumed_at: Optional[datetime] = None,
    meal_type: Optional[str] = None,
    notes: Optional[str] = None,
    care_task_log_id: Optional[int] = None,
    recorded_by: Optional[int] = None,
    schedule_id: Optional[int] = None,
    scheduled_time: Optional[datetime] = None,
) -> List[NutritionIntake]:
    """Write one feed as N intake rows sharing an event_group_id, atomically.

    Rows stay separate underneath — that is what keeps fluid and calorie math
    honest — but they read back as one logged action. When `schedule_id` and
    `scheduled_time` are given, every row carries them, so the feed shows as
    completed on the schedule board via the existing occurrence matching.

    Items with an `item_id` and no explicit facts get calories/macros scaled
    server-side from the saved item's per-unit values.
    """
    if not items:
        raise ValueError("An intake event needs at least one item.")

    from crud.nutrition_library import _account_id_for_patient, _scaled
    from schemas.nutrition_item import NutritionItem

    schedule = _linked_intake_schedule(db, patient_id, schedule_id, scheduled_time)
    when = consumed_at or utc_now()
    group_id = str(uuid.uuid4())
    account_id = _account_id_for_patient(db, patient_id)
    fact_fields = ('calories', 'protein_grams', 'carbs_grams',
                   'fat_grams', 'fiber_grams', 'sodium_mg')
    created: List[NutritionIntake] = []

    try:
        for item_data in items:
            facts = {f: item_data.get(f) for f in fact_fields}
            item_id = item_data.get('item_id')
            if item_id and all(v is None for v in facts.values()):
                saved = db.query(NutritionItem).filter(NutritionItem.id == item_id).first()
                if saved is not None:
                    amount = item_data['amount']
                    facts = {
                        'calories': _scaled(saved.calories_per_unit, amount),
                        'protein_grams': _scaled(saved.protein_per_unit, amount),
                        'carbs_grams': _scaled(saved.carbs_per_unit, amount),
                        'fat_grams': _scaled(saved.fat_per_unit, amount),
                        'fiber_grams': _scaled(saved.fiber_per_unit, amount),
                        'sodium_mg': _scaled(saved.sodium_per_unit, amount),
                    }
            intake = NutritionIntake(
                account_id=account_id,
                patient_id=patient_id,
                care_task_log_id=care_task_log_id,
                schedule_id=schedule_id,
                scheduled_time=scheduled_time,
                event_group_id=group_id,
                item_id=item_id,
                item_name=item_data['item_name'],
                item_type=item_data['item_type'],
                amount=item_data['amount'],
                amount_unit=item_data['amount_unit'],
                feed_route=item_data.get('feed_route'),
                rate_ml_per_hr=item_data.get('rate_ml_per_hr'),
                duration_minutes=item_data.get('duration_minutes'),
                consumed_at=when,
                meal_type=meal_type,
                notes=notes,
                recorded_by=recorded_by,
                created_at=utc_now(),
                updated_at=utc_now(),
                **facts,
            )
            db.add(intake)
            created.append(intake)

        # A schedule-linked feed may carry a post-feed flush: queue its
        # follow-up in the same transaction. Gated on scheduled_time so the
        # flush's own completion (schedule_id set, scheduled_time None)
        # cannot recursively queue another one.
        if schedule is not None and scheduled_time:
            maybe_spawn_flush_followup(
                db, schedule,
                patient_id=patient_id,
                group_id=group_id,
                rows=items,
                consumed_at=when,
                feed_scheduled_time=scheduled_time,
                recorded_by=recorded_by,
            )

        db.commit()
        for intake in created:
            db.refresh(intake)
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating nutrition intake event: {str(e)}")
        raise

    logger.info(f"Created nutrition intake event for patient {patient_id}: "
                f"{len(created)} row(s), group {group_id}")

    # One publish per event, not per row (matches the bulk-completion path).
    _publish_nutrition_mqtt(db, patient_id)
    try:
        from event_publisher import publish_due_counts_changed
        publish_due_counts_changed("nutrition", patient_id)
    except Exception as e:
        logger.error(f"Failed to publish nutrition due-count change: {e}")

    return created

def get_nutrition_intake_by_id(db: Session, intake_id: int) -> Optional[NutritionIntake]:
    """Get a nutrition intake record by ID"""
    return db.query(NutritionIntake).filter(NutritionIntake.id == intake_id).first()

def get_patient_nutrition_intake(
    db: Session,
    patient_id: int,
    limit: int = 50,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    schedule_id: Optional[int] = None,
    item_id: Optional[int] = None,
) -> List[NutritionIntake]:
    """Get nutrition intake records for a patient, optionally bounded by a
    consumed_at date range (UTC datetimes).

    `schedule_id` narrows to the intakes recorded against one nutrition
    schedule — what the dose panel shows as that item's history. Ad-hoc
    intakes carry no schedule, so they are correctly excluded.
    """
    query = db.query(NutritionIntake).filter(NutritionIntake.patient_id == patient_id)
    if schedule_id is not None:
        query = query.filter(NutritionIntake.schedule_id == schedule_id)
    if item_id is not None:
        query = query.filter(NutritionIntake.item_id == item_id)
    if start_date:
        query = query.filter(NutritionIntake.consumed_at >= start_date)
    if end_date:
        query = query.filter(NutritionIntake.consumed_at <= end_date)
    return query.order_by(desc(NutritionIntake.consumed_at), desc(NutritionIntake.id)).limit(limit).all()

def get_daily_nutrition_intake(
    db: Session,
    patient_id: int,
    target_date: date = None,
    tz_offset_minutes: int = None,
    tz=None,
    bucket_by="scheduled",
) -> List[NutritionIntake]:
    """Get nutrition intake records for a specific day.

    Day-boundary precedence: `tz` (the account's IANA ZoneInfo — DST-correct
    and the preferred source) > `tz_offset_minutes` (legacy browser offset,
    minutes the caller's local time is ahead of UTC, US Eastern DST = -240)
    > UTC, matching the other schedule endpoints.

    Bucketing prefers `scheduled_time` over `consumed_at`: a 9pm feed logged
    half an hour late at 12:30am still belongs to the day it was *meant* for,
    not the day it was actually given. Falls back to consumed_at for PRN /
    ad-hoc entries where scheduled_time is NULL. The nutrition overview uses
    the consumed bucket to show intakes on the day they were given.
    """
    if not target_date:
        # Default to the account-local today when a tz is known, not the
        # server's calendar day.
        target_date = utc_now().astimezone(tz).date() if tz else date.today()

    start_utc, end_utc = local_day_range_utc(target_date, tz_offset_minutes, tz)

    bucket_time = NutritionIntake.consumed_at
    if bucket_by == "scheduled":
        bucket_time = func.coalesce(NutritionIntake.scheduled_time, bucket_time)

    return db.query(NutritionIntake)\
        .filter(
            and_(
                NutritionIntake.patient_id == patient_id,
                bucket_time >= start_utc,
                bucket_time < end_utc,
            )
        )\
        .order_by(bucket_time)\
        .all()

def get_nutrition_summary(db: Session, patient_id: int, target_date: date = None, tz_offset_minutes: int = None, tz=None) -> dict:
    """Get daily nutrition summary (totals for calories, water, etc.)"""
    daily_intake = get_daily_nutrition_intake(db, patient_id, target_date, tz_offset_minutes=tz_offset_minutes, tz=tz)
    
    summary = {
        'total_calories': 0,
        'total_protein': 0,
        'total_carbs': 0,
        'total_fat': 0,
        'total_fiber': 0,
        'total_sodium': 0,
        'total_liquids_ml': 0,
        'meal_breakdown': {
            'breakfast': {'count': 0, 'calories': 0},
            'lunch': {'count': 0, 'calories': 0},
            'dinner': {'count': 0, 'calories': 0},
            'snack': {'count': 0, 'calories': 0},
            'supplement': {'count': 0, 'calories': 0}
        },
        'items': []
    }
    
    for intake in daily_intake:
        # Add to totals
        if intake.calories:
            summary['total_calories'] += intake.calories
        if intake.protein_grams:
            summary['total_protein'] += intake.protein_grams
        if intake.carbs_grams:
            summary['total_carbs'] += intake.carbs_grams
        if intake.fat_grams:
            summary['total_fat'] += intake.fat_grams
        if intake.fiber_grams:
            summary['total_fiber'] += intake.fiber_grams
        if intake.sodium_mg:
            summary['total_sodium'] += intake.sodium_mg
            
        # Track liquids (in ml)
        if intake.item_type == 'liquid':
            amount_ml = intake.amount
            # Convert common units to ml
            if intake.amount_unit.lower() in ['oz', 'ounces']:
                amount_ml = intake.amount * 29.5735  # oz to ml
            elif intake.amount_unit.lower() in ['cup', 'cups']:
                amount_ml = intake.amount * 236.588  # cups to ml
            elif intake.amount_unit.lower() in ['liter', 'liters', 'l']:
                amount_ml = intake.amount * 1000  # liters to ml
            
            summary['total_liquids_ml'] += amount_ml
        
        # Meal breakdown
        meal_type = intake.meal_type or 'snack'
        if meal_type in summary['meal_breakdown']:
            summary['meal_breakdown'][meal_type]['count'] += 1
            if intake.calories:
                summary['meal_breakdown'][meal_type]['calories'] += intake.calories
        
        # Add to items list
        summary['items'].append({
            'id': intake.id,
            'item_name': intake.item_name,
            'item_type': intake.item_type,
            'amount': intake.amount,
            'amount_unit': intake.amount_unit,
            'calories': intake.calories,
            'consumed_at': intake.consumed_at.isoformat(),
            'meal_type': intake.meal_type,
            'notes': intake.notes
        })
    
    return summary

def _sync_managed_feed_edit(db, intake, changed):
    fields = {'consumed_at', 'amount', 'amount_unit', 'duration_minutes', 'rate_ml_per_hr'}
    if not (fields.intersection(changed) and intake.event_group_id and intake.scheduled_time and intake.schedule_id):
        return
    from crud.schedule_manager import read_settings
    from schemas.nutrition_flush_followup import NutritionFlushFollowup

    settings = read_settings(db, intake.patient_id)
    if not settings.feeds_enabled or intake.schedule_id not in settings.feed_schedule_ids:
        return
    group = db.query(NutritionIntake).filter_by(patient_id=intake.patient_id,
                                                schedule_id=intake.schedule_id,
                                                event_group_id=intake.event_group_id).all()
    if 'consumed_at' in changed:
        for sibling in group:
            sibling.consumed_at = intake.consumed_at
            sibling.updated_at = intake.updated_at
    flush = db.query(NutritionFlushFollowup).filter_by(patient_id=intake.patient_id, status='pending',
                                                       source_event_group_id=intake.event_group_id).first()
    if flush:
        components = [dict(amount=r.amount, amount_unit=r.amount_unit,
                           duration_minutes=r.duration_minutes, rate_ml_per_hr=r.rate_ml_per_hr) for r in group]
        duration = _feed_duration_minutes(components, intake.schedule)
        flush.due_at = intake.consumed_at + timedelta(minutes=duration)


def update_nutrition_intake(db: Session, intake_id: int, update_data: dict) -> Optional[NutritionIntake]:
    """Update a nutrition intake record"""
    try:
        intake = db.query(NutritionIntake).filter(NutritionIntake.id == intake_id).first()
        if not intake:
            return None
            
        # Update fields
        for field, value in update_data.items():
            if hasattr(intake, field) and field not in ['id', 'created_at']:
                setattr(intake, field, value)
        
        intake.updated_at = utc_now()
        _sync_managed_feed_edit(db, intake, update_data)
        
        db.commit()
        db.refresh(intake)
        
        logger.info(f"Updated nutrition intake record: {intake_id}")

        # Publish to MQTT
        _publish_nutrition_mqtt(db, intake.patient_id)

        # Real-time badge: editing a logged intake can change the nutrition due-count.
        try:
            from event_publisher import publish_due_counts_changed
            publish_due_counts_changed("nutrition", intake.patient_id)
        except Exception as e:
            logger.error(f"Failed to publish nutrition due-count change: {e}")

        return intake
        
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating nutrition intake {intake_id}: {str(e)}")
        raise

def delete_nutrition_intake(db: Session, intake_id: int, whole_event: bool = False) -> bool:
    """Delete a nutrition intake record.

    `whole_event` also removes the sibling rows of the same logged event (a
    multi-item feed or applied preset). The default stays single-row so
    correcting one line of a mix doesn't discard the rest.
    """
    try:
        intake = db.query(NutritionIntake).filter(NutritionIntake.id == intake_id).first()
        if not intake:
            return False

        patient_id = intake.patient_id

        rows = [intake]
        if whole_event and intake.event_group_id:
            rows = db.query(NutritionIntake).filter(
                NutritionIntake.event_group_id == intake.event_group_id,
                NutritionIntake.patient_id == patient_id,
            ).all()
        for row in rows:
            db.delete(row)
        # Removing a whole feed removes its queued flush; removing a logged
        # flush restores the follow-up to pending.
        if whole_event and intake.event_group_id:
            sync_flush_followups_on_void(db, [intake.event_group_id], None, utc_now(), patient_id=patient_id)
        db.commit()

        logger.info(f"Deleted nutrition intake record(s): {[r.id for r in rows]}")

        # Publish to MQTT
        _publish_nutrition_mqtt(db, patient_id)

        # Real-time badge: deleting a logged intake can restore the nutrition due-count.
        try:
            from event_publisher import publish_due_counts_changed
            publish_due_counts_changed("nutrition", patient_id)
        except Exception as e:
            logger.error(f"Failed to publish nutrition due-count change: {e}")

        return True
        
    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting nutrition intake {intake_id}: {str(e)}")
        raise

def get_nutrition_intake_for_care_task(db: Session, care_task_log_id: int) -> List[NutritionIntake]:
    """Get nutrition intake records linked to a specific care task completion"""
    return db.query(NutritionIntake)\
        .filter(NutritionIntake.care_task_log_id == care_task_log_id)\
        .order_by(NutritionIntake.consumed_at)\
        .all()


# =============================================
# NUTRITION GOALS CRUD
# =============================================

from schemas.nutrition_goal import NutritionGoal

def create_nutrition_goal(db: Session, goal_data: dict) -> NutritionGoal:
    """Create a new nutrition goal for a patient"""
    try:
        goal = NutritionGoal(
            **goal_data,
            created_at=utc_now(),
            updated_at=utc_now()
        )
        db.add(goal)
        db.commit()
        db.refresh(goal)
        logger.info(f"Created nutrition goal {goal.id} for patient {goal.patient_id}")
        return goal
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating nutrition goal: {str(e)}")
        raise


def get_nutrition_goal_by_id(db: Session, goal_id: int) -> Optional[NutritionGoal]:
    """Get a nutrition goal by ID"""
    return db.query(NutritionGoal).filter(NutritionGoal.id == goal_id).first()


def get_patient_nutrition_goals(db: Session, patient_id: int, active_only: bool = True) -> List[NutritionGoal]:
    """Get all nutrition goals for a patient"""
    query = db.query(NutritionGoal).filter(NutritionGoal.patient_id == patient_id)
    if active_only:
        query = query.filter(NutritionGoal.is_active == True)
    return query.order_by(desc(NutritionGoal.effective_date)).all()


def get_water_suggestion(db: Session, patient_id: int,
                         schedule_id: int = None, scheduled_time=None,
                         followup_id: int = None):
    """Today's dynamic water suggestion for one spot, or None.

    Wraps the daily-board walk (which computes the whole water plan) and
    picks out the matching row: a flagged schedule occurrence by
    (schedule_id, HH:MM), or a pending flush by followup_id. Used by the
    completion endpoints so a quick-complete pours the suggested amount,
    not the nominal one.
    """
    from crud.scheduling import get_scheduled_nutrition
    from utils.datetime_utils import resolve_tz_for_patient

    tz = resolve_tz_for_patient(db, patient_id)
    today = utc_now().astimezone(tz).date()
    for row in get_scheduled_nutrition(db, today, patient_id, tz=tz):
        if not row.get('fluid_dynamic'):
            continue
        if followup_id is not None:
            if row.get('followup_id') == followup_id:
                return row.get('suggested_amount')
            continue
        if (row.get('row_kind') == 'schedule'
                and row.get('schedule_id') == schedule_id
                and scheduled_time is not None
                and row['scheduled_time'].strftime('%H:%M') == scheduled_time.strftime('%H:%M')):
            return row.get('suggested_amount')
    return None


def get_current_nutrition_goal(db: Session, patient_id: int) -> Optional[NutritionGoal]:
    """Get the current active nutrition goal for a patient (most recent effective)"""
    now = utc_now()
    return db.query(NutritionGoal)\
        .filter(
            NutritionGoal.patient_id == patient_id,
            NutritionGoal.is_active == True,
            NutritionGoal.effective_date <= now,
            (NutritionGoal.end_date == None) | (NutritionGoal.end_date > now)
        )\
        .order_by(desc(NutritionGoal.effective_date))\
        .first()


def update_nutrition_goal(db: Session, goal_id: int, update_data: dict) -> Optional[NutritionGoal]:
    """Update a nutrition goal"""
    try:
        goal = db.query(NutritionGoal).filter(NutritionGoal.id == goal_id).first()
        if not goal:
            return None
        
        for field, value in update_data.items():
            if hasattr(goal, field) and field not in ['id', 'created_at'] and value is not None:
                setattr(goal, field, value)
        
        goal.updated_at = utc_now()
        db.commit()
        db.refresh(goal)
        logger.info(f"Updated nutrition goal {goal_id}")
        return goal
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating nutrition goal {goal_id}: {str(e)}")
        raise


def delete_nutrition_goal(db: Session, goal_id: int) -> bool:
    """Delete a nutrition goal"""
    try:
        goal = db.query(NutritionGoal).filter(NutritionGoal.id == goal_id).first()
        if not goal:
            return False
        db.delete(goal)
        db.commit()
        logger.info(f"Deleted nutrition goal {goal_id}")
        return True
    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting nutrition goal {goal_id}: {str(e)}")
        raise


# =============================================
# NUTRITION OUTPUTS CRUD
# =============================================

from schemas.nutrition_output import NutritionOutput


def get_patient_bathroom_mqtt_state(db: Session, patient_id: int) -> dict:
    """Bathroom value for the per-patient MQTT combined state: the *kind* of the
    most recent output — 'urine', 'bowel', or 'both' (a mixed diaper logs a urine
    row and a bowel row under the same care_task_log_id). Returns {} if none.
    The MQTT layer filters this by the patient's `sections` config.
    """
    last = (
        db.query(NutritionOutput)
        .filter(NutritionOutput.patient_id == patient_id)
        .order_by(NutritionOutput.occurred_at.desc())
        .first()
    )
    if last is None:
        return {}

    # A mixed diaper logs a urine row + a bowel row together. event_group_id
    # records that association explicitly; the care_task_log_id / matching
    # occurred_at fallbacks below only apply to rows written before that
    # column existed.
    group_q = db.query(NutritionOutput).filter(NutritionOutput.patient_id == patient_id)
    if last.event_group_id:
        group = group_q.filter(NutritionOutput.event_group_id == last.event_group_id).all()
    elif last.care_task_log_id is not None:
        group = group_q.filter(NutritionOutput.care_task_log_id == last.care_task_log_id).all()
    else:
        group = group_q.filter(NutritionOutput.occurred_at == last.occurred_at).all()

    types = set()
    for o in group:
        types.add(o.output_type)
        if getattr(o, 'diaper_soiled', None):  # a soiled diaper implies bowel
            types.add('bowel')

    has_urine, has_bowel = 'urine' in types, 'bowel' in types
    if has_urine and has_bowel:
        kind = 'both'
    elif has_bowel:
        kind = 'bowel'
    elif has_urine:
        kind = 'urine'
    else:
        kind = last.output_type  # e.g. 'vomit' — pass through
    return {'bathroom': kind}


def _publish_bathroom_mqtt(db: Session, patient_id: int):
    """Signal that bathroom/output data changed for a patient. The MQTT module
    recomputes the last-kind and publishes it to the per-patient combined state."""
    try:
        from events import NutritionSensorUpdate, EventSource
        _publish_event_async(NutritionSensorUpdate(
            sensor_type="bathroom",
            value=None,
            timestamp=utc_now(),
            source=EventSource.API,
            metadata={"patient_id": patient_id},
        ))
    except Exception as e:
        logger.error(f"Error publishing bathroom MQTT for patient {patient_id}: {e}")


def normalize_output_fields(db: Session, output_data: dict) -> dict:
    """Keep the redundant output columns consistent with each other.

    `location` and the is_diaper/is_catheter/is_accident booleans describe the
    same thing, as do `bristol_scale` and `consistency`. Both pairs are kept
    populated -- existing consumers read the older half -- so they are derived
    here, in one place, rather than by each caller.
    """
    data = dict(output_data)

    # location <-> booleans
    if data.get('location'):
        data.update(flags_for_location(data['location']))
    else:
        data['location'] = location_from_flags(
            is_diaper=bool(data.get('is_diaper')),
            is_catheter=bool(data.get('is_catheter')),
            is_accident=bool(data.get('is_accident')),
        )

    # bristol <-> consistency
    if data.get('bristol_scale') is not None:
        data['consistency'] = consistency_for_bristol(data['bristol_scale'])
    elif data.get('consistency'):
        data['bristol_scale'] = bristol_for_consistency(data['consistency'])

    # One row per save still belongs to an event.
    if not data.get('event_group_id'):
        data['event_group_id'] = str(uuid.uuid4())

    # Denormalize the owning account so outputs can be scoped like intake.
    if not data.get('account_id') and data.get('patient_id'):
        patient = db.query(Patient).filter(Patient.id == data['patient_id']).first()
        if patient is not None:
            data['account_id'] = patient.account_id

    return data


def create_nutrition_output(db: Session, output_data: dict) -> NutritionOutput:
    """Create a new output log entry"""
    try:
        output = NutritionOutput(
            **normalize_output_fields(db, output_data),
            created_at=utc_now(),
            updated_at=utc_now()
        )
        db.add(output)
        db.commit()
        db.refresh(output)
        logger.info(f"Created nutrition output {output.id} for patient {output.patient_id}")
        _publish_bathroom_mqtt(db, output.patient_id)
        return output
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating nutrition output: {str(e)}")
        raise


def get_nutrition_output_by_id(db: Session, output_id: int) -> Optional[NutritionOutput]:
    """Get an output log by ID"""
    return db.query(NutritionOutput).filter(NutritionOutput.id == output_id).first()


def get_patient_nutrition_outputs(
    db: Session, 
    patient_id: int, 
    output_type: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = 100
) -> List[NutritionOutput]:
    """Get output logs for a patient with optional filters"""
    query = db.query(NutritionOutput).filter(NutritionOutput.patient_id == patient_id)
    
    if output_type:
        query = query.filter(NutritionOutput.output_type == output_type)
    if start_date:
        query = query.filter(NutritionOutput.occurred_at >= start_date)
    if end_date:
        query = query.filter(NutritionOutput.occurred_at <= end_date)
    
    return query.order_by(desc(NutritionOutput.occurred_at)).limit(limit).all()


def get_daily_nutrition_outputs(
    db: Session,
    patient_id: int,
    target_date: date = None,
    tz_offset_minutes: int = None,
    tz=None,
) -> List[NutritionOutput]:
    """Get output logs for a specific day.

    See get_daily_nutrition_intake for the tz / tz_offset_minutes contract.
    """
    if target_date is None:
        target_date = utc_now().astimezone(tz).date() if tz else date.today()

    start_utc, end_utc = local_day_range_utc(target_date, tz_offset_minutes, tz)

    return db.query(NutritionOutput)\
        .filter(
            NutritionOutput.patient_id == patient_id,
            NutritionOutput.occurred_at >= start_utc,
            NutritionOutput.occurred_at < end_utc,
        )\
        .order_by(NutritionOutput.occurred_at)\
        .all()


def get_output_summary(db: Session, patient_id: int, target_date: date = None, tz_offset_minutes: int = None, tz=None) -> dict:
    """Get output summary for a day"""
    outputs = get_daily_nutrition_outputs(db, patient_id, target_date, tz_offset_minutes=tz_offset_minutes, tz=tz)
    
    summary = {
        'urine_count': 0,
        'urine_total_ml': 0,
        'bowel_count': 0,
        'vomit_count': 0,
        'diaper_changes': 0,
        'has_concerns': False,
        'concerns': []
    }
    
    # A mixed diaper is one physical change stored as two rows; count the
    # change once. Rows predating the event_group_id column fall back to
    # their own id so they still count individually.
    diaper_groups = set()

    for output in outputs:
        if output.output_type == 'urine':
            summary['urine_count'] += 1
            # Honour every volume unit, not just ml. Qualitative sizes
            # ('smear', 'small', ...) return None and are skipped rather than
            # being guessed at.
            measured_ml = to_ml(output.amount, output.amount_unit)
            if measured_ml is not None:
                summary['urine_total_ml'] += measured_ml
        elif output.output_type == 'bowel':
            summary['bowel_count'] += 1
        elif output.output_type == 'vomit':
            summary['vomit_count'] += 1

        if output.is_diaper:
            diaper_groups.add(output.event_group_id or f'row-{output.id}')

        # Check for concerns
        if output.has_blood:
            summary['has_concerns'] = True
            summary['concerns'].append(f"Blood detected in {output.output_type}")
        if output.has_mucus:
            summary['has_concerns'] = True
            summary['concerns'].append(f"Mucus detected in {output.output_type}")
        if output.pain_reported:
            summary['has_concerns'] = True
            summary['concerns'].append(f"Pain reported during {output.output_type}")
        if output.straining:
            summary['has_concerns'] = True
            summary['concerns'].append(f"Straining reported during {output.output_type}")

    summary['diaper_changes'] = len(diaper_groups)

    return summary


def update_nutrition_output(db: Session, output_id: int, update_data: dict) -> Optional[NutritionOutput]:
    """Update an output log entry"""
    try:
        output = db.query(NutritionOutput).filter(NutritionOutput.id == output_id).first()
        if not output:
            return None
        
        for field, value in update_data.items():
            if hasattr(output, field) and field not in ['id', 'created_at'] and value is not None:
                setattr(output, field, value)
        
        output.updated_at = utc_now()
        db.commit()
        db.refresh(output)
        logger.info(f"Updated nutrition output {output_id}")
        _publish_bathroom_mqtt(db, output.patient_id)
        return output
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating nutrition output {output_id}: {str(e)}")
        raise


def delete_nutrition_output(db: Session, output_id: int) -> bool:
    """Delete an output log entry"""
    try:
        output = db.query(NutritionOutput).filter(NutritionOutput.id == output_id).first()
        if not output:
            return False
        pid = output.patient_id
        db.delete(output)
        db.commit()
        logger.info(f"Deleted nutrition output {output_id}")
        _publish_bathroom_mqtt(db, pid)
        return True
    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting nutrition output {output_id}: {str(e)}")
        raise


# =============================================
# NUTRITION SCHEDULES CRUD
# =============================================

from schemas.nutrition_schedule import NutritionSchedule, NutritionScheduleComponent


def _set_schedule_components(db: Session, schedule: NutritionSchedule, components: List[dict]):
    """Replace a schedule's whole component list (empty list clears it)."""
    schedule.components.clear()
    db.flush()
    for order, comp in enumerate(components):
        comp_data = dict(comp)
        comp_data.setdefault('sort_order', order)
        db.add(NutritionScheduleComponent(schedule_id=schedule.id, **comp_data))


def schedule_components_as_intake_items(schedule: NutritionSchedule) -> List[dict]:
    """A schedule's component mix as ready-to-log intake item dicts.

    Names, types, and scaled facts come from each component's saved item, so
    completion records the real nutritional content of the mix rather than
    just the schedule's single default_calories.

    Flush-flagged components are excluded: the post-feed flush is not given
    with the meal — completing the feed spawns a follow-up event for it.
    """
    from crud.nutrition_library import _scaled

    items = []
    for comp in sorted(schedule.components, key=lambda c: c.sort_order):
        item = comp.item
        if item is None or comp.is_flush:
            continue
        items.append({
            'item_id': item.id,
            'item_name': item.name,
            'item_type': item.item_type,
            'amount': comp.amount,
            'amount_unit': comp.amount_unit,
            'feed_route': comp.feed_route,
            'rate_ml_per_hr': comp.rate_ml_per_hr,
            'duration_minutes': comp.duration_minutes,
            'calories': _scaled(item.calories_per_unit, comp.amount),
            'protein_grams': _scaled(item.protein_per_unit, comp.amount),
            'carbs_grams': _scaled(item.carbs_per_unit, comp.amount),
            'fat_grams': _scaled(item.fat_per_unit, comp.amount),
            'fiber_grams': _scaled(item.fiber_per_unit, comp.amount),
            'sodium_mg': _scaled(item.sodium_per_unit, comp.amount),
        })
    return items


def schedule_flush_components(schedule: NutritionSchedule) -> List[dict]:
    """The schedule's flush-flagged components — the water given AFTER the
    feed, surfaced to the completion dialog as an informational note and
    turned into a follow-up event when the feed is marked done."""
    comps = []
    for comp in sorted(schedule.components, key=lambda c: c.sort_order):
        item = comp.item
        if item is None or not comp.is_flush:
            continue
        comps.append({
            'item_id': item.id,
            'item_name': item.name,
            'amount': comp.amount,
            'amount_unit': comp.amount_unit,
            'is_flush': True,
        })
    return comps


FLUSH_FALLBACK_DURATION_MINUTES = 60.0


def known_feed_duration_minutes(rows: List[dict], schedule: NutritionSchedule) -> Optional[float]:
    """Recorded or calculable feed run time, excluding the flush.

    Precedence: an explicit duration on a logged row wins; else the whole
    mix's fluid volume divided by the pump rate — for a tube-fed patient the
    formula AND the juices all run through the pump, and items are not
    always typed tube_feed, so neither sum nor rate is gated on the type.
    Rate falls back from the logged rows to the schedule's components.
    """
    explicit = [r['duration_minutes'] for r in rows
                if r.get('duration_minutes') not in (None, 0)]
    if explicit:
        return float(max(explicit))

    # to_ml refuses non-volume units (grams, servings), so food rows add no
    # run time — only what actually flows through the pump counts.
    total_ml = sum(to_ml(r.get('amount'), r.get('amount_unit')) or 0
                   for r in rows)
    rate = next((r['rate_ml_per_hr'] for r in rows
                 if r.get('rate_ml_per_hr') not in (None, 0)), None)
    if rate is None:
        rate = next((c.rate_ml_per_hr for c in schedule.components
                     if not c.is_flush and c.rate_ml_per_hr not in (None, 0)), None)
    if total_ml and rate:
        return total_ml / float(rate) * 60.0

    return None


def _feed_duration_minutes(rows: List[dict], schedule: NutritionSchedule) -> float:
    """Keep a flush coming due even if the run time has not been specified."""
    return known_feed_duration_minutes(rows, schedule) or FLUSH_FALLBACK_DURATION_MINUTES


def maybe_spawn_flush_followup(
    db: Session,
    schedule: NutritionSchedule,
    *,
    patient_id: int,
    group_id: str,
    rows: List[dict],
    consumed_at: datetime,
    feed_scheduled_time: Optional[datetime],
    recorded_by: Optional[int] = None,
):
    """Queue the post-feed flush when this schedule carries one.

    Session-add only — the caller owns the commit, so the follow-up rides
    the same transaction as the feed's intake rows. Idempotent per feed
    occurrence: a second completion of the same (schedule, scheduled_time)
    does not queue a second flush.
    """
    from schemas.nutrition_flush_followup import NutritionFlushFollowup

    flush_comps = schedule_flush_components(schedule)
    if not flush_comps:
        return None

    existing = db.query(NutritionFlushFollowup).filter(
        NutritionFlushFollowup.schedule_id == schedule.id,
        NutritionFlushFollowup.feed_scheduled_time == feed_scheduled_time,
        NutritionFlushFollowup.status == 'pending',
    ).first()
    if existing is not None:
        return None

    # Several flush components collapse into one event: it is one act of
    # running water through the tube. Mixed units are summed in mL.
    if len(flush_comps) == 1:
        amount = flush_comps[0]['amount']
        amount_unit = flush_comps[0]['amount_unit']
    else:
        amount = sum(_intake_amount_to_ml(c['amount'], c['amount_unit']) for c in flush_comps)
        amount_unit = 'ml'

    from crud.nutrition_library import _account_id_for_patient

    duration = _feed_duration_minutes(rows, schedule)
    followup = NutritionFlushFollowup(
        account_id=_account_id_for_patient(db, patient_id),
        patient_id=patient_id,
        schedule_id=schedule.id,
        feed_scheduled_time=feed_scheduled_time,
        source_event_group_id=group_id,
        item_id=flush_comps[0]['item_id'],
        item_name=flush_comps[0]['item_name'],
        amount=amount,
        amount_unit=amount_unit,
        due_at=consumed_at + timedelta(minutes=duration),
        status='pending',
        completed_by=None,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    db.add(followup)
    logger.info(f"Queued flush follow-up for schedule {schedule.id} "
                f"(feed group {group_id}, due in {round(duration, 1)} min)")
    return followup


def sync_flush_followups_on_void(db: Session, event_group_ids: List[str],
                                 user_id: Optional[int], now: datetime, *, patient_id: int) -> dict:
    """Keep flush follow-ups consistent when intake events are voided.

    Feed undo: pending follow-ups spawned by a voided feed are voided too.
    Flush undo: follow-ups whose logged flush was voided go back to pending,
    so the board shows the water as due again. Session-only; caller commits.
    """
    from schemas.nutrition_flush_followup import NutritionFlushFollowup

    groups = [g for g in event_group_ids if g]
    result = {'voided': [], 'restored': []}
    if not groups:
        return result

    pending = db.query(NutritionFlushFollowup).filter(
        NutritionFlushFollowup.patient_id == patient_id,
        NutritionFlushFollowup.source_event_group_id.in_(groups),
        NutritionFlushFollowup.status == 'pending',
    ).all()
    for followup in pending:
        followup.voided_at = now
        followup.voided_by = user_id
        followup.updated_at = now
        result['voided'].append(followup.id)

    completed = db.query(NutritionFlushFollowup).filter(
        NutritionFlushFollowup.patient_id == patient_id,
        NutritionFlushFollowup.completed_intake_group_id.in_(groups),
    ).all()
    for followup in completed:
        followup.status = 'pending'
        followup.completed_intake_group_id = None
        followup.completed_at = None
        followup.completed_by = None
        followup.updated_at = now
        result['restored'].append(followup.id)

    return result


def create_nutrition_schedule(db: Session, schedule_data: dict) -> NutritionSchedule:
    """Create a new nutrition schedule"""
    payload = dict(schedule_data)
    payload["reminder_window_minutes"] = new_reminder_window(db, payload["patient_id"], payload.get("reminder_window_minutes"))
    components = payload.pop('components', None)
    try:
        schedule = NutritionSchedule(
            **payload,
            created_at=utc_now(),
            updated_at=utc_now()
        )
        db.add(schedule)
        db.flush()
        if components:
            _set_schedule_components(db, schedule, components)
        db.commit()
        db.refresh(schedule)
        logger.info(f"Created nutrition schedule {schedule.id} for patient {schedule.patient_id} "
                    f"with {len(components or [])} component(s)")
        return schedule
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating nutrition schedule: {str(e)}")
        raise


def get_nutrition_schedule_by_id(db: Session, schedule_id: int) -> Optional[NutritionSchedule]:
    """Get a nutrition schedule by ID"""
    return db.query(NutritionSchedule).filter(NutritionSchedule.id == schedule_id).first()


def get_patient_nutrition_schedules(
    db: Session, 
    patient_id: int, 
    schedule_type: Optional[str] = None,
    active_only: bool = True
) -> List[NutritionSchedule]:
    """Get nutrition schedules for a patient"""
    query = db.query(NutritionSchedule).filter(NutritionSchedule.patient_id == patient_id)
    
    if schedule_type:
        query = query.filter(NutritionSchedule.schedule_type == schedule_type)
    if active_only:
        query = query.filter(NutritionSchedule.is_active == True)
    
    return query.order_by(NutritionSchedule.schedule_type, NutritionSchedule.name).all()


def update_nutrition_schedule(db: Session, schedule_id: int, update_data: dict) -> Optional[NutritionSchedule]:
    """Update a nutrition schedule"""
    try:
        schedule = db.query(NutritionSchedule).filter(NutritionSchedule.id == schedule_id).first()
        if not schedule:
            return None

        payload = dict(update_data)
        # When present, replaces the whole list; an empty list clears it
        # (which is why it can't ride the value-is-not-None loop below).
        components = payload.pop('components', None)

        for field, value in payload.items():
            if not hasattr(schedule, field) or field in ['id', 'created_at']:
                continue
            # The route dumps with exclude_unset, so a present-but-None
            # clamp is an explicit clear, not an omission.
            if value is None and field not in ('fluid_min_ml', 'fluid_max_ml', 'reminder_window_minutes'):
                continue
            setattr(schedule, field, value)

        if components is not None:
            _set_schedule_components(db, schedule, components)

        schedule.updated_at = utc_now()
        db.commit()
        db.refresh(schedule)
        logger.info(f"Updated nutrition schedule {schedule_id}")
        return schedule
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating nutrition schedule {schedule_id}: {str(e)}")
        raise


def toggle_nutrition_schedule(db: Session, schedule_id: int) -> Optional[NutritionSchedule]:
    """Toggle a nutrition schedule active status"""
    try:
        schedule = db.query(NutritionSchedule).filter(NutritionSchedule.id == schedule_id).first()
        if not schedule:
            return None
        
        schedule.is_active = not schedule.is_active
        schedule.updated_at = utc_now()
        db.commit()
        db.refresh(schedule)
        logger.info(f"Toggled nutrition schedule {schedule_id} to {schedule.is_active}")
        return schedule
    except Exception as e:
        db.rollback()
        logger.error(f"Error toggling nutrition schedule {schedule_id}: {str(e)}")
        raise


def delete_nutrition_schedule(db: Session, schedule_id: int) -> bool:
    """Delete a nutrition schedule"""
    try:
        schedule = db.query(NutritionSchedule).filter(NutritionSchedule.id == schedule_id).first()
        if not schedule:
            return False
        db.delete(schedule)
        db.commit()
        logger.info(f"Deleted nutrition schedule {schedule_id}")
        return True
    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting nutrition schedule {schedule_id}: {str(e)}")
        raise


def create_output_event(db: Session, event_data: dict) -> List[NutritionOutput]:
    """Write one bathroom event as its 1-2 constituent rows, atomically.

    The logging sheet used to fire two independent POSTs and hope both landed;
    a failure between them left half an event in the record. Urine and stool
    are still separate rows -- that is what keeps volume sums and BM counts
    honest -- but they are written in one transaction under one
    event_group_id.

    `event_data` carries the shared fields plus `urine` / `stool` sub-dicts;
    whichever are present decide which rows get written.
    """
    urine = event_data.pop('urine', None)
    stool = event_data.pop('stool', None)
    if not urine and not stool:
        raise ValueError("An output event needs urine, stool, or both.")

    shared = normalize_output_fields(db, event_data)
    group_id = shared['event_group_id']
    created: List[NutritionOutput] = []

    try:
        if urine:
            row = dict(shared)
            row.update(urine)
            row['output_type'] = 'urine'
            row['event_group_id'] = group_id
            # Stool-only descriptors must not leak onto the urine row.
            row['consistency'] = None
            row['bristol_scale'] = None
            row['color'] = None
            created.append(NutritionOutput(**row, created_at=utc_now(), updated_at=utc_now()))

        if stool:
            row = dict(shared)
            row.update(stool)
            row['output_type'] = 'bowel'
            row['event_group_id'] = group_id
            # ...and urine descriptors must not leak onto the stool row.
            row['clarity'] = None
            row['catheter_bag_emptied'] = None
            # A stool row in a diaper means the diaper was soiled.
            row['diaper_soiled'] = shared.get('location') == 'diaper'
            row['diaper_wetness'] = None
            # Re-derive after the stool sub-dict supplied bristol/consistency.
            if row.get('bristol_scale') is not None:
                row['consistency'] = consistency_for_bristol(row['bristol_scale'])
            elif row.get('consistency'):
                row['bristol_scale'] = bristol_for_consistency(row['consistency'])
            created.append(NutritionOutput(**row, created_at=utc_now(), updated_at=utc_now()))

        for row_obj in created:
            db.add(row_obj)
        db.commit()
        for row_obj in created:
            db.refresh(row_obj)

        logger.info(
            f"Created output event {group_id} for patient {shared.get('patient_id')}: "
            f"{len(created)} row(s)"
        )
        _publish_bathroom_mqtt(db, shared['patient_id'])
        return created
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating output event: {str(e)}")
        raise
