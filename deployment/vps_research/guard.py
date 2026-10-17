"""Fail-closed HTTP boundary for the VPS research-only deployment."""

from __future__ import annotations

from flask import Flask, jsonify, request


ALLOWED_ROUTE_METHODS = frozenset(
    {
        ("auth.get_security_config", "GET"),
        ("auth.login", "POST"),
        ("auth.logout", "POST"),
        ("auth.get_user_info", "GET"),
        ("health.api_health_check", "GET"),
        ("kline.get_kline", "GET"),
        ("market.get_public_config", "GET"),
        ("market.get_market_types", "GET"),
        ("market.get_menu_footer_config", "GET"),
        ("market.search_symbols", "GET"),
        ("market.get_hot_symbols", "GET"),
        ("market.get_watchlist", "GET"),
        ("market.add_watchlist", "POST"),
        ("market.remove_watchlist", "POST"),
        ("market.get_watchlist_prices", "GET"),
        ("market.get_price", "GET"),
        ("policy.get_broker_market_policy", "GET"),
        ("settings.get_public_config", "GET"),
        ("settings.get_brand_config", "GET"),
        ("settings.get_market_catalog", "GET"),
        ("strategy.list_script_templates", "GET"),
        ("strategy.verify_strategy", "POST"),
        ("strategy.get_strategy_workspace", "GET"),
        ("strategy.get_unread_notification_count", "GET"),
        ("strategy.get_strategy_notifications", "GET"),
        ("strategy.list_script_sources", "GET"),
        ("strategy.get_script_source_detail", "GET"),
        ("strategy.create_script_source", "POST"),
        ("strategy.update_script_source", "POST"),
        ("strategy.update_script_source", "PUT"),
        ("strategy.compile_script_source_v2", "POST"),
        ("strategy.delete_script_source", "DELETE"),
        ("strategy.delete_script_source", "POST"),
        ("strategy.list_script_source_versions", "GET"),
        ("strategy.get_script_source_version", "GET"),
        ("strategy.restore_script_source_version", "POST"),
        ("backtest_center.run_strategy_backtest", "POST"),
        ("backtest_center.list_strategy_backtests", "GET"),
        ("backtest_center.get_strategy_backtest", "GET"),
    }
)


def install_research_guard(app: Flask) -> None:
    """Validate the current route map, then deny every unlisted request."""
    registered = {
        (rule.endpoint, method)
        for rule in app.url_map.iter_rules()
        for method in (rule.methods or ())
        if method not in {"HEAD", "OPTIONS"}
    }
    missing = sorted(ALLOWED_ROUTE_METHODS - registered)
    if missing:
        names = ", ".join(f"{endpoint} {method}" for endpoint, method in missing)
        raise RuntimeError(f"required research routes are missing: {names}")

    @app.before_request
    def _enforce_research_route_policy():
        rule = request.url_rule
        if rule is None or (rule.endpoint, request.method) not in ALLOWED_ROUTE_METHODS:
            return jsonify(
                {
                    "error": "research_only",
                    "message": "This VPS is limited to research and synchronous backtests.",
                }
            ), 403
        return None
