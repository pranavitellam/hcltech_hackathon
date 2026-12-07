"""The three role routers. Each is guarded once, at router level, so a module adding
endpoints to /api/customer, /api/staff or /api/admin cannot forget the role check.

To add endpoints from a module: define a plain APIRouter there (no prefix, no guard)
and include it in the matching list below.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.advisor import routes as advisor_routes
from app.assistant import routes as assistant_routes
from app.auth import routes as auth_routes
from app.auth.deps import require_roles
from app.audit import routes as audit_routes
from app.auth.schemas import STAFF_ROLES
from app.catalog import routes as catalog_routes
from app.claims import routes as claim_routes
from app.knowledge import routes as knowledge_routes
from app.payments import routes as payment_routes
from app.policies import routes as policy_routes
from app.pricing import routes as pricing_routes
from app.underwriting import routes as uw_routes

CUSTOMER_ROLES = ("customer",)
ADMIN_ROLES = ("admin",)

CUSTOMER_MODULES = [auth_routes.customer, pricing_routes.customer, uw_routes.customer, claim_routes.customer,
                    payment_routes.customer, policy_routes.customer, advisor_routes.customer,
                    assistant_routes.customer]
STAFF_MODULES = [auth_routes.staff, uw_routes.staff, claim_routes.staff]
ADMIN_MODULES = [auth_routes.admin, audit_routes.admin, knowledge_routes.admin]


def build_api_router() -> APIRouter:
    api = APIRouter()
    for public_router in (auth_routes.public, catalog_routes.public, pricing_routes.public, uw_routes.public,
                          claim_routes.public, payment_routes.public, advisor_routes.public):
        api.include_router(public_router)

    for prefix, roles, modules in (
        ("/api/customer", CUSTOMER_ROLES, CUSTOMER_MODULES),
        ("/api/staff", STAFF_ROLES, STAFF_MODULES),
        ("/api/admin", ADMIN_ROLES, ADMIN_MODULES),
    ):
        guarded = APIRouter(prefix=prefix, dependencies=[Depends(require_roles(*roles))])
        for module_router in modules:
            guarded.include_router(module_router)
        api.include_router(guarded)
    return api
