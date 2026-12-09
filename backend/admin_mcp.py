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
"""Streamable HTTP endpoint for the patient-scoped administration tools."""
import hmac
import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

from crud import business_tools, calendar_tools, medication_plan, provider_tools
from db import SessionLocal
from models.users import AuditLog
from modules.calendar_coverage import publish_coverage_changes

logger = logging.getLogger(__name__)
TOOLS = {**medication_plan.TOOLS, **calendar_tools.TOOLS, **provider_tools.TOOLS, **business_tools.TOOLS}
READ_TOOLS = (medication_plan.ReadPlan, calendar_tools.ReadCalendar,
              provider_tools.ReadProviders, business_tools.ReadBusinesses)
ADDITIVE_TOOLS = (calendar_tools.CreateCalendarEntry, business_tools.CreateBusiness)


def register_admin_mcp(app, session_factory=SessionLocal):
    token = os.getenv("SHH_MCP_TOKEN", "")
    patient = os.getenv("SHH_MCP_PATIENT_ID", "")
    host = os.getenv("SHH_MCP_HOST", "").strip()
    try:
        patient_id = int(patient)
    except ValueError:
        patient_id = 0

    valid_token = re.fullmatch(r"[a-zA-Z0-9_-]{32,}", token) and token != os.getenv("JWT_SECRET_KEY")
    if not host or not 0 < patient_id <= 2147483647 or not valid_token:
        if token or patient or host:
            logger.warning("Invalid MCP configuration. Care profile tools are disabled.")

        async def disabled(request):
            return JSONResponse({"detail": "MCP disabled"}, status_code=404)

        app.router.routes.append(Route("/mcp", disabled, methods=["GET", "POST", "DELETE"]))
        return

    tools = {
        name: Tool(name=name, description=model.__doc__, input_schema=model.model_json_schema(),
                   annotations=ToolAnnotations(read_only_hint=model in READ_TOOLS, open_world_hint=False,
                                               destructive_hint=model not in (*READ_TOOLS, *ADDITIVE_TOOLS)))
        for name, model in TOOLS.items()
    }

    async def list_tools(context, params):
        return ListToolsResult(tools=list(tools.values()))

    def run(name, arguments):
        model = TOOLS.get(name)
        if model is None:
            raise medication_plan.PlanError("Unknown tool")
        # Strict JSON accepts ISO dates while keeping booleans and strings out
        # of numeric fields such as medication IDs and scheduled dose amounts.
        data = model.model_validate_json(json.dumps(arguments), strict=True)
        with session_factory() as db, db.begin():
            changed = set()
            if name in calendar_tools.TOOLS:
                result, changed = calendar_tools.execute(db, patient_id, data)
            elif name in provider_tools.TOOLS:
                result = provider_tools.execute(db, patient_id, data)
            elif name in business_tools.TOOLS:
                result = business_tools.execute(db, patient_id, data)
            else:
                result = medication_plan.execute(db, patient_id, data)
            if model not in READ_TOOLS:
                db.add(AuditLog(
                    action=f"mcp.{name}", resource_type="patient", resource_id=patient_id,
                    details=json.dumps(result),
                ))
        return result, changed

    async def call_tool(context, params):
        try:
            result, changed = await run_in_threadpool(run, params.name, params.arguments or {})
        except (ValidationError, medication_plan.PlanError) as exc:
            return CallToolResult(is_error=True, content=[TextContent(type="text", text=str(exc))])
        except HTTPException as exc:
            return CallToolResult(is_error=True, content=[TextContent(type="text", text=str(exc.detail))])
        except Exception as exc:
            # Database errors may include SQL parameters with private patient data.
            logger.error("MCP operation failed (%s)", type(exc).__name__)
            return CallToolResult(is_error=True, content=[TextContent(type="text", text="Unable to complete the care profile action")])
        if changed:
            # The event loop delivers schedule notifications after the write and audit commit.
            try:
                await publish_coverage_changes(patient_id, changed)
            except Exception as exc:
                logger.warning("MCP calendar notification failed (%s)", type(exc).__name__)
        return CallToolResult(structured_content=result, content=[TextContent(type="text", text=json.dumps(result))])

    server = Server(
        "Smart Home Health", version="0.8.5",
        instructions=("Read get_calendar, get_medication_plan, get_providers, or get_businesses before writing. "
                      "Use the care profile ID and revision from the directory or plan being changed. "
                      "Providers belong to one care profile. Businesses are shared across the account. "
                      "Deleting a provider or business deactivates the record. Calendar edits use the entry ID "
                      "and affect the whole series for recurring events."),
        on_list_tools=list_tools, on_call_tool=call_tool,
        get_tool_input_schema=lambda name: tools[name].input_schema if name in tools else None,
    )
    endpoint = server.streamable_http_app(
        stateless_http=True, json_response=True, max_request_body_size=128 * 1024,
        transport_security=TransportSecuritySettings(allowed_hosts=[host], allowed_origins=[]),
    )

    async def authenticate(request, call_next):
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(value.encode(), token.encode()):
            return JSONResponse({"detail": "MCP bearer token required"}, status_code=401,
                                headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    endpoint.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)

    # The SDK owns the /mcp route and its session-manager lifespan. Include the
    # latter in FastAPI's lifespan alongside the existing startup/shutdown hooks.
    app.include_router(APIRouter(lifespan=endpoint.router.lifespan_context))
    app.router.routes.append(Route("/mcp", endpoint))
