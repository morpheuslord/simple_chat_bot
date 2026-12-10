"""Who may do what: roles, areas and access levels for dashboard users."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from scb_core.db.enums import AccessLevel, AdminArea, AdminRole

from ..ports import AdminRecord

AccessMap = dict[AdminArea, AccessLevel]

_EDIT, _VIEW, _NONE = AccessLevel.EDIT, AccessLevel.VIEW, AccessLevel.NONE


class AccessPolicy:
    """The one place that turns a user's role into the access they really have.

    Owners can do everything and cannot be limited. Editors and viewers get a
    fixed preset. Custom users get their stored map; an area that is missing
    or holds a value we do not know counts as `none`.
    """

    PRESETS: ClassVar[Mapping[AdminRole, Mapping[AdminArea, AccessLevel]]] = {
        AdminRole.OWNER: dict.fromkeys(AdminArea, _EDIT),
        AdminRole.EDITOR: {
            AdminArea.BOTS: _EDIT,
            AdminArea.KNOWLEDGE: _EDIT,
            AdminArea.REQUESTS: _VIEW,
            AdminArea.BANS: _EDIT,
            AdminArea.PLAYGROUND: _EDIT,
            AdminArea.COST: _VIEW,
            AdminArea.PROVIDERS: _VIEW,
            AdminArea.SETTINGS: _NONE,
            AdminArea.USERS: _NONE,
        },
        AdminRole.VIEWER: {
            AdminArea.BOTS: _VIEW,
            AdminArea.KNOWLEDGE: _VIEW,
            AdminArea.REQUESTS: _VIEW,
            AdminArea.BANS: _VIEW,
            AdminArea.PLAYGROUND: _VIEW,
            AdminArea.COST: _VIEW,
            AdminArea.PROVIDERS: _NONE,
            AdminArea.SETTINGS: _NONE,
            AdminArea.USERS: _NONE,
        },
    }

    @classmethod
    def effective(cls, role: AdminRole, stored: Mapping[str, Any]) -> AccessMap:
        """A complete {area: level} map for a role and its stored permissions."""
        preset = cls.PRESETS.get(role)
        if preset is not None:
            return dict(preset)
        if role != AdminRole.CUSTOM:
            return dict.fromkeys(AdminArea, _NONE)
        return {area: cls._level(stored.get(area.value)) for area in AdminArea}

    @classmethod
    def of(cls, admin: AdminRecord) -> AccessMap:
        return cls.effective(admin.role, admin.permissions)

    @classmethod
    def allows(cls, admin: AdminRecord, area: AdminArea, level: AccessLevel) -> bool:
        return admin.is_active and cls.of(admin)[area].covers(level)

    @classmethod
    def reaches(cls, actor: AdminRecord, role: AdminRole, stored: Mapping[str, Any]) -> bool:
        """Can `actor` manage a user with this role and map?

        Owners manage everyone. Anyone else only manages non-owners whose
        access is no wider than their own, so nobody can hand out (or take
        over an account with) more than they already have.
        """
        if actor.role == AdminRole.OWNER:
            return True
        if role == AdminRole.OWNER:
            return False
        mine = cls.of(actor)
        theirs = cls.effective(role, stored)
        return all(mine[area].covers(level) for area, level in theirs.items())

    @classmethod
    def to_store(cls, role: AdminRole, access: Mapping[AdminArea, AccessLevel]) -> dict[str, str]:
        """What to save in `admins.permissions`: a full map for custom, nothing for presets."""
        if role != AdminRole.CUSTOM:
            return {}
        return {area.value: access.get(area, _NONE).value for area in AdminArea}

    @staticmethod
    def _level(value: Any) -> AccessLevel:
        try:
            return AccessLevel(value)
        except (TypeError, ValueError):
            return _NONE
