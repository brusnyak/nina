"""Permission evaluation helpers.

Defines a :class:`PermissionRule` dataclass (action, resource, effect) and
functions to evaluate a single action/resource pair or a list of resources
against an ordered list of rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from typing import Iterable

ALLOW = "allow"
ASK = "ask"
DENY = "deny"

_EFFECTS = {ALLOW, ASK, DENY}


@dataclass(frozen=True)
class PermissionRule:
    """A single permission rule.

    ``action`` and ``resource`` support whole-value fnmatch wildcards (``*``,
    ``?``). ``effect`` must be one of ``allow``, ``ask``, ``deny``.
    """

    action: str
    resource: str
    effect: str

    def __post_init__(self) -> None:
        if self.effect not in _EFFECTS:
            raise ValueError(
                f"invalid effect {self.effect!r}; must be one of {sorted(_EFFECTS)}"
            )

    def matches(self, action: str, resource: str) -> bool:
        """Return True if this rule's action/resource match the given values."""
        return fnmatch(action, self.action) and fnmatch(resource, self.resource)


def matching(rules: Iterable[PermissionRule], action: str, resource: str) -> bool:
    """True if any rule matches (lets callers distinguish explicit ask from no-match)."""
    return any(rule.matches(action, resource) for rule in rules)


def evaluate(rules: Iterable[PermissionRule], action: str, resource: str) -> str:
    """Return the effect of the last matching rule, else ``'ask'``.

    Rules are evaluated in order; the last rule whose action and resource both
    match (via fnmatch wildcards) wins. If no rule matches, returns ``'ask'``.
    """
    result = ASK
    for rule in rules:
        if rule.matches(action, resource):
            result = rule.effect
    return result


def evaluate_multi(
    rules: Iterable[PermissionRule], action: str, resources: Iterable[str]
) -> str:
    """Evaluate one action against many resources.

    Precedence: any ``deny`` -> ``deny``, else any ``ask`` -> ``ask``,
    else ``allow``. Each resource is evaluated with :func:`evaluate`.
    """
    has_ask = False
    for resource in resources:
        effect = evaluate(rules, action, resource)
        if effect == DENY:
            return DENY
        if effect == ASK:
            has_ask = True
    return ASK if has_ask else ALLOW
