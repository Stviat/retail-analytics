"""Run: python -m uvicorn api:app --host 127.0.0.1 --port 8000"""
import os
from contextlib import closing
from datetime import date
from typing import Literal

import duckdb
from fastapi import FastAPI, HTTPException

from metric_query import CATALOG, query


def create_app(database):
    service = FastAPI(title="零售经营指标查询", version="0.3",
                      description="金额以分返回。结束日和截止日均不含当天。缺数时返回缺失批次。")

    @service.get("/metrics", summary="查看指标和公式")
    def metrics():
        return {key: {"name": name, "formula": formula} for key, (name, formula) in CATALOG.items()}

    @service.get("/query", summary="按门店查询指标，可展开每天及交易明细")
    def get_query(store: str, metric: Literal["paid", "cash_net", "order_net"],
                  start: date, end: date, cutoff: date,
                  grain: Literal["period", "day"] = "period", compare: bool = False, details: bool = False):
        try:
            with closing(duckdb.connect(str(database), read_only=True)) as db:
                return query(db, store, start, end, cutoff, metric, grain, compare, details)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (duckdb.IOException, duckdb.CatalogException) as exc:
            raise HTTPException(503, "数据库不可用，请确认第二阶段数据已导入") from exc

    return service


app = create_app(os.environ.get("RETAIL_DB", "retail.duckdb"))
