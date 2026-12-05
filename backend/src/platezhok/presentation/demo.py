from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from platezhok.domain.showcases import public_catalog


class DemoOrderView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    amount_minor: int
    status: str
    fulfillment_status: str
    source: str


class DemoScenarioView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    profile: str
    title: str
    summary: str
    expectation: str
    orders: list[DemoOrderView]


class DemoProfileView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    name: str
    trade: str
    channel: str
    intake: str
    id_prefix: str
    path: str


class DemoCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["replay"]
    synthetic: Literal[True]
    live: Literal[False]
    shop_count: Literal[1]
    shop_note: str
    profiles: list[DemoProfileView]
    scenarios: list[DemoScenarioView]


def register_demo(router: APIRouter) -> None:
    @router.get("/demo/catalog")
    def demo_catalog() -> JSONResponse:
        try:
            payload = DemoCatalog.model_validate(public_catalog()).model_dump()
        except ValidationError:
            return JSONResponse(status_code=500, content={"error": "invalid_configuration"})
        return JSONResponse(content=payload)
