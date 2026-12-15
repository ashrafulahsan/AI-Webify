"""Record-level access: which rows a granted permission reaches."""

from app.shared.access.scopes import Access, ScopeRule, scope_condition

__all__ = ["Access", "ScopeRule", "scope_condition"]
