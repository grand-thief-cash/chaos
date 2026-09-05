from typing import Dict, Any, Iterator, List, Optional

from artemis.consts.task_params import ADJUST_NONE
from artemis.core.clients.dept_clients import HTTPDeptServiceClient


# Unified field name constants (matching PhoenixA v2). security_id is the
# physical identity stored by bars_* tables; symbol is response decoration.
_V2_BARS_FIELDS = [
    "security_id",
    "trade_date",
    "symbol",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
]


def _normalize_bars_v2_to_cache(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rename v2 fields to CacheEngine-compatible names: trade_date→date, symbol→code."""
    out = []
    for bar in bars:
        row = dict(bar)
        if "trade_date" in row and "date" not in row:
            row["date"] = row.pop("trade_date")
        if "symbol" in row and "code" not in row:
            row["code"] = row.pop("symbol")
        out.append(row)
    return out


class PhoenixAClient(HTTPDeptServiceClient):
    """
    Client for interacting with PhoenixA service.
    Inherits HTTPDeptServiceClient for OTEL traceparent injection + connection pooling.

    All methods use PhoenixA v2 API with unified field naming:
      - symbol (not code)
      - trade_date (not date)
      - period (not timeframe/freq)
    """

    # ──────────── Securities (v2) ────────────

    def upsert_securities(self, payload: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        """Batch upsert securities via v2 API."""
        path = "/api/v2/securities/upsert"
        try:
            resp = self.post(path, payload)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_securities_failure',
                    'run_id': run_id,
                    'path': path,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_securities_exception',
                    'run_id': run_id,
                    'error': str(e),
                })
            raise

    def get_securities(
        self,
        *,
        symbols: Optional[List[str]] = None,
        asset_type: str = "stock",
        market: str = "zh_a",
        exchanges: Optional[List[str]] = None,
        status: Optional[str] = None,
        limit: int = 20000,
    ) -> Dict[int, Dict[str, Any]]:
        """Query securities from v2 API. Returns dict keyed by security_id."""
        path = "/api/v2/securities"
        params: Dict[str, Any] = {
            "limit": str(limit),
            "asset_type": asset_type,
            "market": market,
        }
        if symbols:
            params["symbol_list"] = ",".join([str(s) for s in symbols if str(s).strip()])
        if exchanges:
            params["exchange"] = ",".join([str(e).strip().upper() for e in exchanges if str(e).strip()])
        if status:
            params["status"] = status

        result: Dict[int, Dict[str, Any]] = {}
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                data = resp.json()
                rows = data.get("data") or data.get("list") or []
                for item in rows:
                    if isinstance(item, dict) and item.get("security_id") is not None:
                        sid = int(item["security_id"])
                        result[sid] = {
                            "security_id": sid,
                            "symbol": str(item.get("symbol", "")),
                            "name": str(item.get("name", "")),
                            "full_name": str(item.get("full_name", "")) if item.get("full_name") is not None else "",
                            "exchange": str(item.get("exchange", "")).upper(),
                            "asset_type": str(item.get("asset_type", asset_type)),
                            "market": str(item.get("market", market)),
                            "status": str(item.get("status", "")),
                            "list_date": str(item.get("list_date", "")) if item.get("list_date") is not None else "",
                            "delist_date": str(item.get("delist_date", "")) if item.get("delist_date") is not None else "",
                        }
            return result
        except Exception as e:
            if self.logger:
                self.logger.error({'event': 'phoenixA_get_securities_failed', 'error': str(e)})
            return {}

    def get_security_by_id(self, security_id: int) -> Optional[Dict[str, Any]]:
        """Fetch a single security by security_id via v2 API.

        Uses GET /api/v2/securities/{security_id} (targeted, O(1)) — prefer this
        over get_securities() when resolving one id → symbol.

        Returns None if the id is non-positive or the security is not found
        (404). A 5xx response or network error is RAISED (not swallowed) so the
        caller surfaces a 500 instead of misreporting a server fault as a
        "not found" user error.
        """
        if not security_id or security_id <= 0:
            return None
        path = f"/api/v2/securities/{security_id}"
        try:
            resp = self.get(path, {})
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_security_by_id_failed',
                    'security_id': security_id,
                    'error': str(e),
                })
            raise
        if resp.status_code == 404:
            return None
        if not (200 <= resp.status_code < 300):
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_security_by_id_non_2xx',
                    'security_id': security_id,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                })
            raise RuntimeError(
                f"phoenixA get_security_by_id({security_id}) failed: status {resp.status_code}"
            )
        data = resp.json()
        item = data.get("data") if isinstance(data, dict) else data
        if isinstance(item, dict):
            return item
        return None

    def search_securities(
        self,
        *,
        q: Optional[str] = None,
        asset_type: str = "stock",
        market: str = "zh_a",
        exchange: Optional[str] = None,
        status: Optional[str] = None,
        name: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """One-pass securities search via GET /api/v2/securities/search.

        Returns ``{items, total, limit, offset}`` computed over phoenixA's L1
        snapshot in a single request, so list and count cannot diverge (the
        legacy /securities + /securities/count pair did two requests and had an
        inconsistency window). ``q`` is the unified free-text term: symbol
        exact (case-insensitive) OR name contains (case-sensitive).
        """
        path = "/api/v2/securities/search"
        params: Dict[str, Any] = {
            "asset_type": asset_type,
            "market": market,
            "limit": str(limit),
            "offset": str(offset),
        }
        if q:
            params["q"] = q
        if exchange:
            params["exchange"] = exchange
        if status:
            params["status"] = status
        if name:
            params["name"] = name
        if symbol:
            params["symbol"] = symbol
        try:
            resp = self.get(path, params)
        except Exception as e:
            if self.logger:
                self.logger.error({'event': 'phoenixA_search_securities_failed', 'error': str(e)})
            raise
        if not (200 <= resp.status_code < 300):
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_search_securities_non_2xx',
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                })
            raise RuntimeError(f"phoenixA search_securities failed: status {resp.status_code}")
        data = resp.json()
        payload = data.get("data") if isinstance(data, dict) else data
        if not isinstance(payload, dict):
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        items = payload.get("items") or []
        return {
            "items": items,
            "total": payload.get("total", len(items)),
            "limit": payload.get("limit", limit),
            "offset": payload.get("offset", offset),
        }

    def _build_security_id_params(
        self,
        *,
        security_id: Optional[int],
        security_ids: Optional[List[int]],
    ) -> Dict[str, str]:
        """Build query params for a security_id-only phoenixA endpoint.

        Strict identity — never silently degrade to an unfiltered query:
          - A supplied id must be positive. `security_id=0` /
            `security_ids=[...,0,...]` raise (0 is invalid; None means not supplied).
          - Only when NO identity is supplied at all is `{}` returned (unfiltered
            is intentional).

        Query methods catch the ValueError and return empty so callers (factor
        engine) degrade gracefully instead of receiving unrelated rows.
        """
        ids: List[int] = []
        if security_id is not None:
            if security_id <= 0:
                raise ValueError(f"security_id must be a positive integer, got {security_id}")
            ids.append(int(security_id))
        # `is not None` (not truthiness) so an explicit empty list is treated as
        # "supplied" — it contributes no ids but is NOT silently treated as
        # "no identity" (which would degrade to an unfiltered query).
        if security_ids is not None:
            for i in security_ids:
                if i <= 0:
                    raise ValueError(f"security_ids contains a non-positive value: {i}")
                ids.append(int(i))
        if not ids:
            supplied = (security_id is not None) or (security_ids is not None)
            if supplied:
                raise ValueError(
                    f"could not resolve security_id from supplied identity "
                    f"(security_id={security_id!r}, security_ids={security_ids!r}); "
                    "ensure the security exists in security_registry (run STOCK_ZH_A_LIST first), "
                    "or omit the identity param to query unfiltered"
                )
            return {}
        if len(ids) == 1:
            return {"security_id": str(ids[0])}
        return {"security_ids": ",".join(str(i) for i in ids)}

    # ──────────── Bars (v2) ────────────
    #
    # Bars API contract is security_id-native (§3.6, §3.2). Query methods take
    # `security_id` only (no symbol convenience — removed in the no-compat
    # round); `market`/`asset_type` are path params on
    # `/api/v2/bars/{asset_type}/{market}` and are sent as such. `upsert_bars`
    # receives rows that already carry `security_id` — the download task
    # resolves symbol→security_id via get_security_map_for_task before calling
    # (§10.d.2).

    def upsert_bars(
        self,
        *,
        asset_type: str = "stock",
        market: str = "zh_a",
        period: str,
        adjust: str,
        extension_kind: str = "",
        bars: List[Dict[str, Any]],
        ext: Optional[List[Dict[str, Any]]] = None,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert bars via v2 API.

        Each bar/ext row MUST carry a security_id resolved from security_registry.
        extension_kind selects an optional non-canonical extension schema; it is
        not a bars source/version discriminator.
        """
        path = f"/api/v2/bars/{asset_type}/{market}/upsert"
        payload = {
            "meta": {
                "period": period,
                "adjust": adjust,
            },
            "bars": bars,
        }
        if ext:
            if not extension_kind:
                raise ValueError("extension_kind is required when ext is present")
            payload["meta"]["extension_kind"] = extension_kind
            payload["ext"] = ext
        try:
            resp = self.post(path, payload)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_bars_failed',
                    'run_id': run_id,
                    'status': resp.status_code,
                    'asset_type': asset_type,
                    'market': market,
                    'bars_count': len(bars),
                    'body_snippet': resp.text[:120],
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_bars_exception',
                    'run_id': run_id,
                    'error': str(e),
                })
            raise

    def get_bars(
        self,
        *,
        asset_type: str = "stock",
        market: str = "zh_a",
        security_id: int,
        start_date: str,
        end_date: str,
        period: str = "daily",
        adjust: str = ADJUST_NONE,
        fields: Optional[List[str]] = None,
        limit: int = 5000,
        normalize_for_cache: bool = True,
    ) -> List[Dict[str, Any]]:
        """Unified bars query via v2 API with pagination.

        Identity is security_id (Phase 4); the bars endpoint is single-security
        (GET /api/v2/bars/{asset_type}/{market} reads `security_id` only). If
        normalize_for_cache=True, renames trade_date→date and symbol→code for
        CacheEngine compatibility (security_id is preserved on each row).
        """
        return list(self.iter_bars(
            asset_type=asset_type,
            market=market,
            security_id=security_id,
            start_date=start_date,
            end_date=end_date,
            period=period,
            adjust=adjust,
            fields=fields,
            limit=limit,
            normalize_for_cache=normalize_for_cache,
        ))

    def iter_bars(
        self,
        *,
        asset_type: str = "stock",
        market: str = "zh_a",
        security_id: int,
        start_date: str,
        end_date: str,
        period: str = "daily",
        adjust: str = ADJUST_NONE,
        fields: Optional[List[str]] = None,
        limit: int = 5000,
        normalize_for_cache: bool = True,
    ) -> Iterator[Dict[str, Any]]:
        """Paginated bars iterator via v2 API.

        Identity is security_id (Phase 4); the bars endpoint is single-security
        (GET /api/v2/bars/{asset_type}/{market} reads `security_id` only).
        """
        path = f"/api/v2/bars/{asset_type}/{market}"
        request_fields = fields or _V2_BARS_FIELDS
        page_size = max(int(limit or 0), 1)
        offset = 0

        # Fail-closed at the client boundary: a non-positive security_id must
        # NOT be sent to phoenixA (would 400) or silently degrade. Return empty
        # so callers degrade gracefully, matching the query-method contract.
        if not isinstance(security_id, int) or security_id <= 0:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_bars_invalid_security_id',
                    'security_id': security_id,
                    'path': path,
                })
            return
        id_params = {"security_id": str(security_id)}

        try:
            while True:
                params: Dict[str, Any] = {
                    **id_params,
                    "start_date": start_date,
                    "end_date": end_date,
                    "period": period,
                    "adjust": adjust,
                    "fields": ",".join(request_fields),
                    "limit": page_size,
                    "offset": offset,
                }
                resp = self.get(path, params=params)
                if not (200 <= resp.status_code < 300):
                    if self.logger:
                        self.logger.error({
                            'event': 'phoenixA_get_bars_failed',
                            'path': path,
                            'status': resp.status_code,
                            'id_params': id_params,
                            'period': period,
                            'offset': offset,
                            'body_snippet': resp.text[:120],
                        })
                    return

                batch = self._coerce_hist_rows(resp.json())
                if not batch:
                    return

                if normalize_for_cache:
                    batch = _normalize_bars_v2_to_cache(batch)

                for row in batch:
                    yield row

                if len(batch) < page_size:
                    return

                offset += len(batch)
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_bars_exception',
                    'id_params': id_params,
                    'period': period,
                    'error': str(e),
                })
            raise

    def get_bars_last_update(
        self,
        *,
        asset_type: str = "stock",
        market: str = "zh_a",
        period: str,
        adjust: str,
        security_ids: Optional[List[int]] = None,
    ) -> Dict[int, str]:
        """Query last update dates for securities via v2 API.

        Identity is security_id. Returns {security_id: last_update_date};
        bars_* physical storage and the API contract are both security_id-native.
        """
        path = f"/api/v2/bars/{asset_type}/{market}/last_update"
        try:
            id_params = self._build_security_id_params(
                security_id=None, security_ids=security_ids,
            )
        except Exception as resolve_err:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_security_id_resolve_failed',
                    'path': path,
                    'error': str(resolve_err),
                })
            return {}
        if not id_params:
            return {}

        params: Dict[str, Any] = {"period": period, "adjust": adjust, **id_params}
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                # phoenixA returns {data: [{security_id, symbol, last_update}, ...]}.
                rows = self._coerce_hist_rows(resp.json())
                return {int(r["security_id"]): str(r.get("last_update", ""))
                        for r in rows if r.get("security_id")}
            return {}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_bars_last_update_failed',
                    'period': period,
                    'adjust': adjust,
                    'error': str(e),
                })
            return {}

    # ──────────── Phase 0 ODS inputs (v2) ────────────

    def _upsert_ods_rows(
        self,
        *,
        path: str,
        event: str,
        rows: List[Dict[str, Any]],
        run_id: Optional[int | str] = None,
    ) -> bool:
        try:
            resp = self.post(path, rows)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.error({
                    "event": f"{event}_failed",
                    "run_id": run_id,
                    "status": resp.status_code,
                    "row_count": len(rows),
                    "body_snippet": resp.text[:120],
                })
            return ok
        except Exception as exc:
            if self.logger:
                self.logger.error({
                    "event": f"{event}_exception",
                    "run_id": run_id,
                    "error": str(exc),
                })
            raise

    def _get_ods_last_updates(
        self,
        *,
        path: str,
        param_name: Optional[str] = None,
        values: Optional[List[str]] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        params = dict(extra_params or {})
        if param_name and values:
            params[param_name] = ",".join(values)
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                payload = resp.json()
                data = payload.get("data", payload)
                if isinstance(data, dict):
                    return {
                        str(key): str(value)
                        for key, value in data.items()
                        if value
                    }
            return {}
        except Exception as exc:
            if self.logger:
                self.logger.error({
                    "event": "phoenixA_get_ods_last_updates_failed",
                    "path": path,
                    "error": str(exc),
                })
            raise

    def get_margin_summary_last_update(self) -> str:
        result = self._get_ods_last_updates(
            path="/api/v2/capital-flows/margin-summary/last-update",
        )
        return result.get("last_update", "")

    def get_hsgt_last_updates(self, symbols: List[str]) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path="/api/v2/capital-flows/hsgt/last-update",
            param_name="symbols",
            values=symbols,
        )

    def get_qvix_last_updates(
        self, symbols: List[str], source: Optional[str] = None,
    ) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path="/api/v2/option-market-data/qvix/last-update",
            param_name="symbols",
            values=symbols,
            extra_params={"source": source} if source else None,
        )

    def get_cffex_index_option_last_updates(
        self, products: List[str],
    ) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path="/api/v2/option-market-data/cffex-index-options/last-update",
            param_name="products",
            values=products,
        )

    def get_option_daily_stats_last_updates(
        self, exchanges: List[str],
    ) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path="/api/v2/option-market-data/daily-stats/last-update",
            param_name="exchanges",
            values=exchanges,
        )

    def get_industry_weight_last_updates(
        self,
        index_codes: List[str],
        *,
        source: str = "amazing_data",
        taxonomy: str = "swhy",
        market: str = "zh_a",
    ) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path=(
                f"/api/v2/taxonomy/{source}/{taxonomy}/{market}"
                "/industry-weights/last-update"
            ),
            param_name="index_codes",
            values=index_codes,
        )

    def get_industry_daily_last_updates(
        self,
        index_codes: List[str],
        *,
        source: str = "amazing_data",
        taxonomy: str = "swhy",
        market: str = "zh_a",
    ) -> Dict[str, str]:
        return self._get_ods_last_updates(
            path=(
                f"/api/v2/taxonomy/{source}/{taxonomy}/{market}"
                "/industry-daily/last-update"
            ),
            param_name="index_codes",
            values=index_codes,
        )

    def upsert_margin_summary(
        self, *, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path="/api/v2/capital-flows/margin-summary/upsert",
            event="phoenixA_upsert_margin_summary",
            rows=rows,
            run_id=run_id,
        )

    def upsert_hsgt_daily(
        self, *, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path="/api/v2/capital-flows/hsgt/upsert",
            event="phoenixA_upsert_hsgt_daily",
            rows=rows,
            run_id=run_id,
        )

    def upsert_qvix_daily(
        self, *, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path="/api/v2/option-market-data/qvix/upsert",
            event="phoenixA_upsert_qvix_daily",
            rows=rows,
            run_id=run_id,
        )

    def upsert_cffex_index_option_daily(
        self, *, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path="/api/v2/option-market-data/cffex-index-options/upsert",
            event="phoenixA_upsert_cffex_index_option_daily",
            rows=rows,
            run_id=run_id,
        )

    def upsert_option_daily_stats(
        self, *, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path="/api/v2/option-market-data/daily-stats/upsert",
            event="phoenixA_upsert_option_daily_stats",
            rows=rows,
            run_id=run_id,
        )

    def _domain_last_updates(
        self,
        *,
        path: str,
        id_param: str,
        ids: List[int],
        event: str,
        source: str,
    ) -> Dict[int, str]:
        normalized = sorted({int(value) for value in ids if int(value) > 0})
        if not normalized:
            return {}
        try:
            resp = self.get(path, {id_param: ",".join(map(str, normalized))})
            if 200 <= resp.status_code < 300:
                payload = resp.json()
                data = payload.get("data", payload)
                if isinstance(data, dict):
                    return {
                        int(key): str(value)
                        for key, value in data.items()
                        if str(key).isdigit() and value
                    }
            return {}
        except Exception as exc:
            if self.logger:
                self.logger.error({"event": event, "source": source, "error": str(exc)})
            raise

    def _query_domain_rows(
        self,
        *,
        path: str,
        id_param: str,
        ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        normalized = sorted({int(value) for value in ids if int(value) > 0})
        if not normalized:
            raise ValueError(f"{id_param} must contain a positive integer")
        page_size = min(max(int(limit), 1), 5000)
        offset = 0
        result: List[Dict[str, Any]] = []
        while True:
            params: Dict[str, Any] = {
                id_param: ",".join(map(str, normalized)),
                "limit": str(page_size),
                "offset": str(offset),
            }
            if start_date:
                params["start_date"] = start_date
            if end_date:
                params["end_date"] = end_date
            if extra_params:
                params.update({
                    str(key): str(value)
                    for key, value in extra_params.items()
                    if value is not None and str(value) != ""
                })
            resp = self.get(path, params)
            if not 200 <= resp.status_code < 300:
                raise RuntimeError(f"PhoenixA domain query failed: {resp.status_code}")
            rows = self._coerce_hist_rows(resp.json())
            result.extend(rows)
            if len(rows) < page_size:
                return result
            offset += len(rows)

    def list_macro_series(self) -> List[Dict[str, Any]]:
        resp = self.get("/api/v2/macro-series")
        if not 200 <= resp.status_code < 300:
            raise RuntimeError(f"PhoenixA macro series query failed: {resp.status_code}")
        return self._coerce_hist_rows(resp.json())

    def get_macro_indicator_last_updates(self, *, source: str, series_ids: List[int]) -> Dict[int, str]:
        return self._domain_last_updates(
            path=f"/api/v2/macro-indicators/{source}/last-update",
            id_param="series_ids",
            ids=series_ids,
            event="phoenixA_macro_indicator_last_update_failed",
            source=source,
        )

    def upsert_macro_indicators(self, *, source: str, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/macro-indicators/{source}/upsert",
            event="phoenixA_upsert_macro_indicators",
            rows=rows,
            run_id=run_id,
        )

    def query_macro_indicators(
        self,
        *,
        source: str,
        series_ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        return self._query_domain_rows(
            path=f"/api/v2/macro-indicators/{source}",
            id_param="series_ids",
            ids=series_ids,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )

    def list_industry_series(self) -> List[Dict[str, Any]]:
        resp = self.get("/api/v2/industry-series")
        if not 200 <= resp.status_code < 300:
            raise RuntimeError(f"PhoenixA industry series query failed: {resp.status_code}")
        return self._coerce_hist_rows(resp.json())

    def get_industry_indicator_last_updates(self, *, source: str, series_ids: List[int]) -> Dict[int, str]:
        return self._domain_last_updates(
            path=f"/api/v2/industry-indicators/{source}/last-update",
            id_param="series_ids",
            ids=series_ids,
            event="phoenixA_industry_indicator_last_update_failed",
            source=source,
        )

    def upsert_industry_indicators(self, *, source: str, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/industry-indicators/{source}/upsert",
            event="phoenixA_upsert_industry_indicators",
            rows=rows,
            run_id=run_id,
        )

    def query_industry_indicators(
        self,
        *,
        source: str,
        series_ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        return self._query_domain_rows(
            path=f"/api/v2/industry-indicators/{source}",
            id_param="series_ids",
            ids=series_ids,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )

    def list_commodity_spots(self) -> List[Dict[str, Any]]:
        resp = self.get("/api/v2/commodity-spot-series")
        if not 200 <= resp.status_code < 300:
            raise RuntimeError(f"PhoenixA commodity spot series query failed: {resp.status_code}")
        return self._coerce_hist_rows(resp.json())

    def get_commodity_spot_last_updates(self, *, source: str, spot_ids: List[int]) -> Dict[int, str]:
        return self._domain_last_updates(
            path=f"/api/v2/commodity-spots/{source}/last-update",
            id_param="spot_ids",
            ids=spot_ids,
            event="phoenixA_commodity_spot_last_update_failed",
            source=source,
        )

    def upsert_commodity_spots(self, *, source: str, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/commodity-spots/{source}/upsert",
            event="phoenixA_upsert_commodity_spots",
            rows=rows,
            run_id=run_id,
        )

    def query_commodity_spots(
        self,
        *,
        source: str,
        spot_ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        return self._query_domain_rows(
            path=f"/api/v2/commodity-spots/{source}",
            id_param="spot_ids",
            ids=spot_ids,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )

    def get_security_valuation_last_updates(self, *, source: str, security_ids: List[int]) -> Dict[int, str]:
        return self._domain_last_updates(
            path=f"/api/v2/security-valuations/{source}/last-update",
            id_param="security_ids",
            ids=security_ids,
            event="phoenixA_security_valuation_last_update_failed",
            source=source,
        )

    def upsert_security_valuations(self, *, source: str, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/security-valuations/{source}/upsert",
            event="phoenixA_upsert_security_valuations",
            rows=rows,
            run_id=run_id,
        )

    def query_security_valuations(
        self,
        *,
        source: str,
        security_ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        return self._query_domain_rows(
            path=f"/api/v2/security-valuations/{source}",
            id_param="security_ids",
            ids=security_ids,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )

    def get_earnings_consensus_last_updates(self, *, source: str, security_ids: List[int]) -> Dict[int, str]:
        return self._domain_last_updates(
            path=f"/api/v2/earnings-consensus/{source}/last-update",
            id_param="security_ids",
            ids=security_ids,
            event="phoenixA_earnings_consensus_last_update_failed",
            source=source,
        )

    def upsert_earnings_consensus(self, *, source: str, rows: List[Dict[str, Any]], run_id: Optional[int | str] = None) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/earnings-consensus/{source}/upsert",
            event="phoenixA_upsert_earnings_consensus",
            rows=rows,
            run_id=run_id,
        )

    def query_earnings_consensus(
        self,
        *,
        source: str,
        security_ids: List[int],
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        return self._query_domain_rows(
            path=f"/api/v2/earnings-consensus/{source}",
            id_param="security_ids",
            ids=security_ids,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )


    def upsert_equity_structures(
        self,
        *,
        source: str,
        rows: List[Dict[str, Any]],
        run_id: Optional[int | str] = None,
    ) -> bool:
        return self._upsert_ods_rows(
            path=f"/api/v2/equity-structure/{source}/upsert",
            event="phoenixA_upsert_equity_structures",
            rows=rows,
            run_id=run_id,
        )

    def upsert_security_events(
        self,
        *,
        source: str,
        event_type: str,
        rows: List[Dict[str, Any]],
        run_id: Optional[int | str] = None,
    ) -> bool:
        path = f"/api/v2/security-events/{source}/{event_type}/upsert"
        try:
            resp = self.post(path, rows)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.error({
                    "event": "phoenixA_upsert_security_events_failed",
                    "run_id": run_id,
                    "source": source,
                    "event_type": event_type,
                    "status": resp.status_code,
                    "row_count": len(rows),
                    "body_snippet": resp.text[:120],
                })
            return ok
        except Exception as exc:
            if self.logger:
                self.logger.error({
                    "event": "phoenixA_upsert_security_events_exception",
                    "run_id": run_id,
                    "source": source,
                    "event_type": event_type,
                    "error": str(exc),
                })
            raise

    def get_security_event_last_updates(
        self,
        *,
        source: str,
        event_type: str,
        security_ids: List[int],
    ) -> Dict[int, str]:
        ids = sorted({
            int(value)
            for value in security_ids
            if int(value) > 0
        })
        if not ids:
            return {}
        path = f"/api/v2/security-events/{source}/{event_type}/last-update"
        resp = self.get(
            path,
            {"security_ids": ",".join(str(value) for value in ids)},
        )
        if not 200 <= resp.status_code < 300:
            raise RuntimeError(
                f"phoenixA security event last-update failed: {resp.status_code}"
            )
        rows = self._coerce_hist_rows(resp.json())
        return {
            int(row["security_id"]): str(row.get("last_update") or "")
            for row in rows
            if row.get("security_id")
        }

    def get_security_events(
        self,
        *,
        source: str,
        event_type: str,
        title: Optional[str] = None,
        security_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        path = f"/api/v2/security-events/{source}/{event_type}"
        page_size = 5000
        offset = 0
        result: List[Dict[str, Any]] = []
        while True:
            params: Dict[str, Any] = {
                "limit": str(page_size),
                "offset": str(offset),
            }
            if title:
                params["title"] = title
            if security_ids:
                params["security_ids"] = ",".join(
                    str(int(value))
                    for value in security_ids
                    if int(value) > 0
                )
            resp = self.get(path, params)
            if not 200 <= resp.status_code < 300:
                raise RuntimeError(
                    f"phoenixA security event query failed: {resp.status_code}"
                )
            rows = self._coerce_hist_rows(resp.json())
            result.extend(rows)
            if len(rows) < page_size:
                return result
            offset += len(rows)

    # ──────────── Taxonomy (v2) ────────────

    def sync_mappings_from_constituents(
        self,
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Sync taxonomy_security_map from industry_constituent + taxonomy_category JOIN."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/mapping/sync_from_constituents"
        try:
            resp = self.post(path, {})
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_sync_mappings_failure',
                    'run_id': run_id,
                    'source': source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_sync_mappings_exception',
                    'run_id': run_id,
                    'source': source,
                    'error': str(e),
                })
            return False

    def upsert_taxonomy_categories(
        self,
        categories: List[Dict[str, Any]],
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert taxonomy categories via v2 API."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/categories/upsert"
        try:
            resp = self.post(path, categories)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_taxonomy_failure',
                    'run_id': run_id,
                    'source': source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(categories) if categories else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_taxonomy_exception',
                    'run_id': run_id,
                    'source': source,
                    'error': str(e),
                })
            raise

    # ──────────── Internal helpers ────────────

    def _coerce_hist_rows(self, payload: Any) -> List[Dict[str, Any]]:
        rows = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def upsert_industry_constituents(self, constituents: List[Dict[str, Any]], data_source: str, taxonomy: str = "", market: str = "zh_a", run_id: Optional[int | str] = None) -> bool:
        """Upsert industry index constituents via v2 API."""
        path = f"/api/v2/taxonomy/{data_source}/{taxonomy}/{market}/industry-constituents/upsert"
        try:
            resp = self.post(path, constituents)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_industry_constituents_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(constituents) if constituents else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_industry_constituents_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'error': str(e),
                })
            raise

    def upsert_industry_weights(self, weights: List[Dict[str, Any]], data_source: str, taxonomy: str = "", market: str = "zh_a", run_id: Optional[int | str] = None) -> bool:
        """Upsert industry index constituent daily weights via v2 API."""
        path = f"/api/v2/taxonomy/{data_source}/{taxonomy}/{market}/industry-weights/upsert"
        try:
            resp = self.post(path, weights)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_industry_weights_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(weights) if weights else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_industry_weights_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'error': str(e),
                })
            raise

    def upsert_industry_daily(self, bars: List[Dict[str, Any]], data_source: str, taxonomy: str = "", market: str = "zh_a", run_id: Optional[int | str] = None) -> bool:
        """Upsert industry index daily bars via v2 API."""
        path = f"/api/v2/taxonomy/{data_source}/{taxonomy}/{market}/industry-daily/upsert"
        try:
            resp = self.post(path, bars)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_industry_daily_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(bars) if bars else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_industry_daily_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'error': str(e),
                })
            raise

    # ──────────── Financial Statements (v2) ────────────

    def upsert_financial_statements(
        self,
        statements: List[Dict[str, Any]],
        data_source: str,
        statement_type: str,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert financial statements via v2 API."""
        path = f"/api/v2/financial/{data_source}/{statement_type}/upsert"
        try:
            resp = self.post(path, statements)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_financial_statements_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'statement_type': statement_type,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(statements) if statements else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_financial_statements_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'statement_type': statement_type,
                    'error': str(e),
                })
            raise

    def query_financial_statements(
        self,
        *,
        source: str,
        statement_type: str,
        security_id: Optional[int] = None,
        security_ids: Optional[List[int]] = None,
        period_start: str = "",
        period_end: str = "",
        ann_date_before: str = "",
        reporting_period: str = "",
        reporting_periods: Optional[List[str]] = None,
        report_type: str = "",
        statement_code: str = "",
        comp_type_code: Optional[int] = None,
        fields: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """Query financial statements via v2 API.

        Identity is security_id (Phase 3). Omit identity to query unfiltered.
        """
        path = f"/api/v2/financial/{source}/{statement_type}"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        try:
            params.update(self._build_security_id_params(
                security_id=security_id, security_ids=security_ids,
            ))
        except Exception as resolve_err:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_security_id_resolve_failed',
                    'path': path,
                    'error': str(resolve_err),
                })
            return {"data": [], "total": 0}
        if period_start:
            params["period_start"] = period_start
        if period_end:
            params["period_end"] = period_end
        if ann_date_before:
            params["ann_date_before"] = ann_date_before
        if reporting_period:
            params["reporting_period"] = reporting_period
        if reporting_periods:
            params["reporting_periods"] = ",".join(reporting_periods)
        if report_type:
            params["report_type"] = report_type
        if statement_code:
            params["statement_code"] = statement_code
        if comp_type_code is not None:
            params["comp_type_code"] = str(comp_type_code)
        if fields:
            params["fields"] = ",".join([str(f) for f in fields if str(f).strip()])
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"data": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_financial_statements_failed',
                    'source': source,
                    'statement_type': statement_type,
                    'error': str(e),
                })
            return {"data": [], "total": 0}

    # ──────────── Corporate Actions (v2) ────────────

    def upsert_corporate_actions(
        self,
        actions: List[Dict[str, Any]],
        data_source: str,
        action_type: str,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert corporate actions via v2 API."""
        path = f"/api/v2/corporate-action/{data_source}/{action_type}/upsert"
        try:
            resp = self.post(path, actions)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_corporate_actions_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'action_type': action_type,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(actions) if actions else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_corporate_actions_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'action_type': action_type,
                    'error': str(e),
                })
            raise

    def query_corporate_actions(
        self,
        *,
        source: str,
        action_type: str,
        security_id: Optional[int] = None,
        security_ids: Optional[List[int]] = None,
        period_start: str = "",
        period_end: str = "",
        report_period: str = "",
        ann_date_before: str = "",
        progress_code: str = "",
        fields: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """Query corporate actions via v2 API. Identity is security_id (Phase 3).
        Omit identity to query unfiltered."""
        path = f"/api/v2/corporate-action/{source}/{action_type}"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        try:
            params.update(self._build_security_id_params(
                security_id=security_id, security_ids=security_ids,
            ))
        except Exception as resolve_err:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_security_id_resolve_failed',
                    'path': path,
                    'error': str(resolve_err),
                })
            return {"data": [], "total": 0}
        if period_start:
            params["period_start"] = period_start
        if period_end:
            params["period_end"] = period_end
        if report_period:
            params["report_period"] = report_period
        if ann_date_before:
            params["ann_date_before"] = ann_date_before
        if progress_code:
            params["progress_code"] = progress_code
        if fields:
            params["fields"] = ",".join([str(f) for f in fields if str(f).strip()])
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"data": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_corporate_actions_failed',
                    'source': source,
                    'action_type': action_type,
                    'error': str(e),
                })
            return {"data": [], "total": 0}

    # ──────────── Adjust Factors (v2) ────────────

    def upsert_adjust_factors(
        self,
        factors: List[Dict[str, Any]],
        data_source: str,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert adjust factor rows via v2 API."""
        path = f"/api/v2/adjust-factors/{data_source}/upsert"
        try:
            resp = self.post(path, factors)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_adjust_factors_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(factors) if factors else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_adjust_factors_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'error': str(e),
                })
            raise

    def query_adjust_factors(
        self,
        *,
        source: str,
        security_id: Optional[int] = None,
        security_ids: Optional[List[int]] = None,
        start_date: str = "",
        end_date: str = "",
        fields: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """Query adjust factor rows via v2 API. Identity is security_id (Phase 3).
        Omit identity to query unfiltered."""
        path = f"/api/v2/adjust-factors/{source}"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        try:
            params.update(self._build_security_id_params(
                security_id=security_id, security_ids=security_ids,
            ))
        except Exception as resolve_err:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_security_id_resolve_failed',
                    'path': path,
                    'error': str(resolve_err),
                })
            return {"data": [], "total": 0}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if fields:
            params["fields"] = ",".join([str(f) for f in fields if str(f).strip()])
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"data": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_adjust_factors_failed',
                    'source': source,
                    'error': str(e),
                })
            return {"data": [], "total": 0}

    # ──────────── Long Hu Bang (v2) ────────────

    def upsert_long_hu_bang(
        self,
        rows: List[Dict[str, Any]],
        data_source: str,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Upsert long hu bang rows via v2 API."""
        path = f"/api/v2/long-hu-bang/{data_source}/upsert"
        try:
            resp = self.post(path, rows)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_long_hu_bang_failure',
                    'run_id': run_id,
                    'source': data_source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(rows) if rows else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_long_hu_bang_exception',
                    'run_id': run_id,
                    'source': data_source,
                    'error': str(e),
                })
            raise

    def query_long_hu_bang(
        self,
        *,
        source: str,
        security_id: Optional[int] = None,
        security_ids: Optional[List[int]] = None,
        trade_date: str = "",
        start_date: str = "",
        end_date: str = "",
        reason_type: str = "",
        trader_name: str = "",
        flow_mark: Optional[int] = None,
        fields: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """Query long hu bang rows via v2 API. Identity is security_id (Phase 3).
        Omit identity to query unfiltered."""
        path = f"/api/v2/long-hu-bang/{source}"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        try:
            params.update(self._build_security_id_params(
                security_id=security_id, security_ids=security_ids,
            ))
        except Exception as resolve_err:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_security_id_resolve_failed',
                    'path': path,
                    'error': str(resolve_err),
                })
            return {"data": [], "total": 0}
        if trade_date:
            params["trade_date"] = trade_date
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if reason_type:
            params["reason_type"] = reason_type
        if trader_name:
            params["trader_name"] = trader_name
        if flow_mark is not None:
            params["flow_mark"] = str(flow_mark)
        if fields:
            params["fields"] = ",".join([str(f) for f in fields if str(f).strip()])
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"data": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_long_hu_bang_failed',
                    'source': source,
                    'error': str(e),
                })
            return {"data": [], "total": 0}

    def query_industry_daily(
        self,
        *,
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        index_code: str,
        start_date: str = "",
        end_date: str = "",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        """Query industry index daily bars via v2 API."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/industry-daily"
        params: Dict[str, Any] = {"index_code": index_code}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if limit:
            params["limit"] = limit
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                data = resp.json()
                return data.get("data", [])
            return []
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_industry_daily_failed',
                    'index_code': index_code,
                    'error': str(e),
                })
            return []

    def query_industry_categories(
        self,
        *,
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        level: Optional[int] = None,
        parent_code: Optional[str] = None,
        name: Optional[str] = None,
        page: int = 1,
        page_size: int = 500,
    ) -> Dict[str, Any]:
        """Query industry taxonomy categories via v2 API."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/categories"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        if level is not None:
            params["level"] = level
        if parent_code is not None:
            params["parent_code"] = parent_code
        if name:
            params["name"] = name
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"list": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_industry_categories_failed',
                    'source': source,
                    'error': str(e),
                })
            return {"list": [], "total": 0}

    def query_industry_constituents_by_index(
        self,
        *,
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        index_code: str,
        page: int = 1,
        page_size: int = 500,
    ) -> Dict[str, Any]:
        """Query industry constituents by index code via v2 API."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/industry-constituents/by_index/{index_code}"
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"list": [], "count": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_constituents_by_index_failed',
                    'index_code': index_code,
                    'error': str(e),
                })
            return {"list": [], "count": 0}

    def query_industry_constituents_by_stock(
        self,
        *,
        source: str,
        taxonomy: str = "",
        market: str = "zh_a",
        con_code: str,
    ) -> List[Dict[str, Any]]:
        """Query industry memberships for a stock via v2 API."""
        path = f"/api/v2/taxonomy/{source}/{taxonomy}/{market}/industry-constituents/by_stock/{con_code}"
        try:
            resp = self.get(path, {})
            if 200 <= resp.status_code < 300:
                return resp.json()
            return []
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_constituents_by_stock_failed',
                    'con_code': con_code,
                    'error': str(e),
                })
            return []

    # ──────────── Taxonomy Mappings (for factor engine) ────────────

    def get_taxonomy_by_security(
        self,
        *,
        security_id: int,
    ) -> List[Dict[str, Any]]:
        """Query all taxonomy mappings for a security via v2 API.

        Identity is security_id (Phase 2 migrated the path to
        `/api/v2/taxonomy/by_security/{security_id}`).

        Returns list of TaxonomySecurityMap entries with fields:
        - source, taxonomy, category_code, category_name, level, parent_code, index_code, symbol, asset_type, market
        - Standardized hierarchy fields exposed by PhoenixA:
          canonical_source, canonical_taxonomy, canonical_level,
          canonical_category_code, canonical_category_name, canonical_parent_code,
          canonical_index_code, derived_flags

        Factor engine should consume PhoenixA canonical/derived fields directly.
        """
        path = f"/api/v2/taxonomy/by_security/{security_id}"
        try:
            resp = self.get(path, {})
            if 200 <= resp.status_code < 300:
                data = resp.json()
                if isinstance(data, list):
                    return data
                return []
            return []
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_taxonomy_by_security_failed',
                    'security_id': security_id,
                    'error': str(e),
                })
            return []

    def get_catalog_capabilities(self, *, refresh: bool = False) -> Dict[str, Any]:
        """Query PhoenixA catalog capabilities for factor-availability analysis."""
        path = "/api/v2/catalog/capabilities"
        params: Dict[str, Any] = {}
        if refresh:
            params["refresh"] = "true"
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                data = resp.json()
                if isinstance(data, dict):
                    data.setdefault("_reachable", True)
                    return data
            return {"capabilities": [], "_reachable": False, "_status_code": resp.status_code}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_catalog_capabilities_failed',
                    'error': str(e),
                })
            return {"capabilities": [], "_reachable": False, "_error": str(e)}

    # ──────────── Research Reports (v2) ────────────
    #
    # Research-report metadata is upserted as status='pending' at list time;
    # after the PDF is sunk to MinIO, the row is updated to status='downloaded'
    # with the MinIO object key. phoenixA's ON CONFLICT preserves status /
    # pdf_object_key / pdf_url / last_error on existing rows, so re-listing
    # already-downloaded reports is safe and idempotent.

    def upsert_research_report(
        self,
        reports: List[Dict[str, Any]],
        source: str,
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Batch upsert research-report metadata (pending) via v2 API."""
        path = f"/api/v2/research-report/{source}/upsert"
        try:
            resp = self.post(path, reports)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_upsert_research_report_failure',
                    'run_id': run_id,
                    'source': source,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                    'count': len(reports) if reports else 0,
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_upsert_research_report_exception',
                    'run_id': run_id,
                    'source': source,
                    'error': str(e),
                })
            raise

    def update_research_report_status(
        self,
        *,
        source: str,
        resource_id: str,
        status: str,
        pdf_object_key: str = "",
        pdf_url: str = "",
        last_error: str = "",
        run_id: Optional[int | str] = None,
    ) -> bool:
        """Update a research report's download status (+ object key / pdf url / error)."""
        path = f"/api/v2/research-report/{source}/{resource_id}/status"
        payload: Dict[str, Any] = {
            'status': status,
            'pdf_object_key': pdf_object_key,
            'pdf_url': pdf_url,
            'last_error': last_error,
        }
        try:
            resp = self.post(path, payload)
            ok = 200 <= resp.status_code < 300
            if not ok and self.logger:
                self.logger.warning({
                    'event': 'phoenixA_update_research_report_status_failure',
                    'run_id': run_id,
                    'source': source,
                    'resource_id': resource_id,
                    'status': resp.status_code,
                    'body_snippet': resp.text[:120],
                })
            return ok
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_update_research_report_status_exception',
                    'run_id': run_id,
                    'source': source,
                    'resource_id': resource_id,
                    'error': str(e),
                })
            raise

    def get_research_report_last_update(self, *, source: str = "eastmoney") -> str:
        """Return MAX(publish_date) among downloaded reports ("" if none)."""
        path = f"/api/v2/research-report/{source}/last-update"
        try:
            resp = self.get(path, {})
            if 200 <= resp.status_code < 300:
                data = resp.json()
                if isinstance(data, dict):
                    val = data.get('last_update')
                    if val is None and isinstance(data.get('data'), dict):
                        val = data['data'].get('last_update')
                    return str(val or "")
            return ""
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_research_report_last_update_failed',
                    'source': source,
                    'error': str(e),
                })
            return ""

    def get_research_report_max_publish_date(
        self,
        *,
        source: str = "eastmoney",
        report_type: str = "",
    ) -> str:
        """Return MAX(publish_date) across ALL research-report rows (any status).

        Used as the list high-water mark: the artemis task lists eastmoney reports
        from this date forward so it only fetches new reports each run.
        """
        path = f"/api/v2/research-report/{source}/max-publish-date"
        params = {"report_type": report_type} if report_type else {}
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                data = resp.json()
                if isinstance(data, dict):
                    val = data.get('max_publish_date')
                    if val is None and isinstance(data.get('data'), dict):
                        val = data['data'].get('max_publish_date')
                    return str(val or "")
            return ""
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_get_research_report_max_publish_date_failed',
                    'source': source,
                    'report_type': report_type,
                    'error': str(e),
                })
            return ""

    def query_research_report_pending(
        self,
        *,
        source: str = "eastmoney",
        report_type: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Query pending/error research reports for downloading (oldest first)."""
        path = f"/api/v2/research-report/{source}/pending"
        params: Dict[str, Any] = {'limit': str(limit)}
        if report_type:
            params['report_type'] = report_type
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                data = resp.json()
                rows = data.get('data') if isinstance(data, dict) else data
                if isinstance(rows, list):
                    return [r for r in rows if isinstance(r, dict)]
            return []
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_research_report_pending_failed',
                    'source': source,
                    'report_type': report_type,
                    'error': str(e),
                })
            return []

    def query_research_report(
        self,
        *,
        source: str,
        subject_id: Optional[int] = None,
        subject_ids: Optional[List[int]] = None,
        resource_id: str = "",
        report_type: str = "",
        start_date: str = "",
        end_date: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """Query research-report download records via v2 API. The subject is
        held in subject_id (namespace per report_type: stock→security_id,
        industry→category_id). Omit to query unfiltered."""
        path = f"/api/v2/research-report/{source}"
        params: Dict[str, Any] = {'page': page, 'page_size': page_size}
        # strict identity (fail-closed): a supplied subject_id must be positive.
        if subject_id is not None and subject_id <= 0:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_research_report_invalid_subject_id',
                    'subject_id': subject_id, 'path': path,
                })
            return {"data": [], "total": 0}
        if subject_ids is not None and any(i <= 0 for i in subject_ids):
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_research_report_invalid_subject_ids',
                    'subject_ids': subject_ids, 'path': path,
                })
            return {"data": [], "total": 0}
        if subject_id is not None:
            params['subject_id'] = str(int(subject_id))
        elif subject_ids is not None and subject_ids:
            params['subject_ids'] = ",".join(str(int(i)) for i in subject_ids)
        if resource_id:
            params['resource_id'] = resource_id
        if report_type:
            params['report_type'] = report_type
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        if status:
            params['status'] = status
        try:
            resp = self.get(path, params)
            if 200 <= resp.status_code < 300:
                return resp.json()
            return {"data": [], "total": 0}
        except Exception as e:
            if self.logger:
                self.logger.error({
                    'event': 'phoenixA_query_research_report_failed',
                    'source': source,
                    'error': str(e),
                })
            return {"data": [], "total": 0}
