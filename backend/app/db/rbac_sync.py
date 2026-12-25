"""Bring the roles/permissions tables in line with a role catalogue.

``sync_catalogue`` uses plain table definitions rather than the ORM models, so a
migration can pass a frozen snapshot of the catalogue *as it was at that revision*
and keep working after the models move on. ``sync_rbac`` applies the current
catalogue and is used by ``python -m app.scripts.seed --rbac-only`` in development.
"""

from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from app.core.permissions import (
    PERMISSION_DESCRIPTIONS,
    ROLE_DESCRIPTIONS,
    ROLE_NAMES,
    ROLE_PERMISSIONS,
    RoleCode,
    permission_module,
    role_scope,
)

_role_permissions = sa.table("role_permissions", sa.column("role_id"), sa.column("permission_id"))


def _code_to_id(conn: Connection, table: sa.TableClause) -> dict[str, int]:
    return {code: id_ for code, id_ in conn.execute(sa.select(table.c.code, table.c.id))}


def sync_catalogue(
    conn: Connection,
    *,
    permissions: Mapping[str, str],
    roles: Mapping[str, tuple[str, list[str]]],
    scopes: Mapping[str, str] | None = None,
    modules: Mapping[str, str] | None = None,
    role_descriptions: Mapping[str, str] | None = None,
) -> None:
    """Upsert permissions and *system* roles and replace each listed role's permission set.

    ``roles`` maps a role code to ``(name, permission codes)``. Later arguments are only
    passed once the columns they write exist: ``scopes`` (role code -> "tenant" |
    "platform", revision 0003), ``modules`` (permission code -> module) and
    ``role_descriptions`` (revision 0005, which also adds company-defined custom roles;
    from then on only rows with ``tenant_id IS NULL`` are treated as system roles).
    Idempotent.
    """
    system_flag = role_descriptions is not None
    role_cols: list[sa.ColumnClause[Any]] = [sa.column("id"), sa.column("code"), sa.column("name")]
    if scopes is not None:
        role_cols.append(sa.column("scope"))
    if system_flag:
        role_cols += [sa.column("tenant_id"), sa.column("is_system"), sa.column("description")]
    roles_t = sa.table("roles", *role_cols)
    perm_cols: list[sa.ColumnClause[Any]] = [sa.column("id"), sa.column("code"), sa.column("description")]
    if modules is not None:
        perm_cols.append(sa.column("module"))
    perms_t = sa.table("permissions", *perm_cols)

    existing = _code_to_id(conn, perms_t)
    for code, description in permissions.items():
        pvalues = {"description": description}
        if modules is not None:
            pvalues["module"] = modules[code]
        if code in existing:
            conn.execute(perms_t.update().where(perms_t.c.code == code).values(**pvalues))
        else:
            conn.execute(perms_t.insert().values(code=code, **pvalues))
    perm_ids = _code_to_id(conn, perms_t)

    system_roles = roles_t.c.tenant_id.is_(None) if system_flag else sa.true()
    existing_roles = {
        code: id_ for code, id_ in conn.execute(sa.select(roles_t.c.code, roles_t.c.id).where(system_roles))
    }
    for code, (name, _) in roles.items():
        values: dict[str, Any] = {"name": name}
        if scopes is not None:
            values["scope"] = scopes[code]
        if system_flag:
            assert role_descriptions is not None
            values["is_system"] = True
            values["description"] = role_descriptions[code]
        if code in existing_roles:
            conn.execute(roles_t.update().where(roles_t.c.id == existing_roles[code]).values(**values))
        else:
            conn.execute(roles_t.insert().values(code=code, **values))
    role_ids = {code: id_ for code, id_ in conn.execute(sa.select(roles_t.c.code, roles_t.c.id).where(system_roles))}

    for code, (_, perms) in roles.items():
        rid = role_ids[code]
        conn.execute(_role_permissions.delete().where(_role_permissions.c.role_id == rid))
        rows = [{"role_id": rid, "permission_id": perm_ids[p]} for p in sorted(perms)]
        if rows:
            conn.execute(_role_permissions.insert(), rows)


def current_catalogue() -> dict:
    return {
        "permissions": {p.value: d for p, d in PERMISSION_DESCRIPTIONS.items()},
        "roles": {r.value: (ROLE_NAMES[r], [p.value for p in ROLE_PERMISSIONS[r]]) for r in RoleCode},
        "scopes": {r.value: role_scope(r) for r in RoleCode},
        "modules": {p.value: permission_module(p) for p in PERMISSION_DESCRIPTIONS},
        "role_descriptions": {r.value: ROLE_DESCRIPTIONS[r] for r in RoleCode},
    }


def sync_rbac(conn: Connection) -> None:
    sync_catalogue(conn, **current_catalogue())
