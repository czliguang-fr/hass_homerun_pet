"""Sensor platform for Homerunpet (霍曼宠物) integration."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import math
import logging
from typing import Any, Callable, Dict, List, Optional

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
    CONCENTRATION_MILLIGRAMS_PER_CUBIC_METER,
    PERCENTAGE,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import HomerunDataUpdateCoordinator
from .entity import HomerunBaseEntity

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class HomerunSensorEntityDescription(SensorEntityDescription):
    """Description for Homerun sensor entities."""

    property_key: str = ""
    value_fn: Callable[[Dict[str, Any]], Any] = lambda p: None


AIR_QUALITY_MAP = {
    0: "优 (Excellent)",
    1: "良 (Good)",
    2: "中 (Moderate)",
    3: "差 (Poor)",
}

def _parse_plan(raw: Any) -> Optional[Dict[str, Any]]:
    """Decode a feed plan string such as "S17f08000100E".

    Layout (from the official app's HrFeedPlanUtils): "S" + enabled flag +
    2-hex weekday cycle + HHMM in UTC + 2-hex portion + 2-hex second-silo
    portion + "E".
    """
    if not isinstance(raw, str) or len(raw) < 13 or raw[0] != "S" or raw[-1] != "E":
        return None
    try:
        cycle = int(raw[2:4], 16)
        hour, minute = int(raw[4:6]), int(raw[6:8])
        portion = int(raw[8:10], 16)
        portion2 = int(raw[10:12], 16)
    except ValueError:
        return None
    now_utc = dt_util.utcnow()
    at_utc = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
    local = dt_util.as_local(at_utc)
    return {
        "enabled": raw[1] == "1",
        "time": local.strftime("%H:%M"),
        "time_utc": f"{hour:02d}:{minute:02d}",
        "portion": portion,
        "portion_2": portion2,
        "repeat": "每天" if cycle == 0x7F else ("单次" if cycle in (0, 1) else f"0x{cycle:02x}"),
        "_utc_hm": (hour, minute),
    }


def _feed_plans(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    plans = [x for x in (_parse_plan(r) for r in (p.get("feed_plan") or [])) if x]
    return sorted(plans, key=lambda x: x["time"])


def _next_feed(p: Dict[str, Any]) -> Optional[datetime]:
    """Next scheduled meal as an aware datetime (from next_feed_plan)."""
    if p.get("next_feed_switch") is False:
        return None
    plan = _parse_plan(p.get("next_feed_plan"))
    if not plan:
        return None
    hour, minute = plan["_utc_hm"]
    now_utc = dt_util.utcnow()
    at = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= now_utc:
        at += timedelta(days=1)
    return at


def _desiccant_left_days(p: Dict[str, Any]) -> Any:
    info = p.get("desiccant_info")
    if not isinstance(info, dict):
        return info
    if info.get("left_days") is not None:
        return info.get("left_days")
    exp = info.get("expire_timestamp")
    if not exp:
        return None
    return max(0, math.ceil((float(exp) - dt_util.utcnow().timestamp()) / 86400))


SENSOR_DESCRIPTIONS: List[HomerunSensorEntityDescription] = [
    HomerunSensorEntityDescription(
        key="pm25",
        name="PM2.5 颗粒物",
        property_key="pm25",
        device_class=SensorDeviceClass.PM25,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=CONCENTRATION_MICROGRAMS_PER_CUBIC_METER,
        value_fn=lambda p: p.get("pm25"),
    ),
    HomerunSensorEntityDescription(
        key="tvoc",
        name="TVOC 有机挥发物",
        property_key="tvoc",
        device_class=SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=CONCENTRATION_MILLIGRAMS_PER_CUBIC_METER,
        value_fn=lambda p: p.get("tvoc"),
    ),
    HomerunSensorEntityDescription(
        key="air_quality",
        name="空气质量",
        property_key="air_quality",
        icon="mdi:air-filter",
        device_class=SensorDeviceClass.AQI,
        value_fn=lambda p: AIR_QUALITY_MAP.get(p.get("air_quality"), p.get("air_quality")),
    ),
    HomerunSensorEntityDescription(
        key="current_temp",
        name="当前温度",
        property_key="current_temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda p: p.get("current_temp"),
    ),
    HomerunSensorEntityDescription(
        key="current_humidity",
        name="当前湿度",
        property_key="current_humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda p: p.get("current_humidity"),
    ),
    HomerunSensorEntityDescription(
        key="filter_life",
        name="滤芯剩余寿命",
        property_key="filter_life",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:air-filter",
        value_fn=lambda p: p.get("filter_life"),
    ),
    HomerunSensorEntityDescription(
        key="battery_percentage",
        name="电池电量",
        property_key="battery_percentage",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda p: p.get("battery_percentage"),
    ),
    HomerunSensorEntityDescription(
        key="toilet_remain_percentage",
        name="猫砂余量",
        property_key="toilet_remain_percentage",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:chart-donut",
        value_fn=lambda p: p.get("toilet_remain_percentage") or p.get("toilet_litter_percent"),
    ),
    HomerunSensorEntityDescription(
        key="countdown_left",
        name="倒计时剩余时间",
        property_key="countdown_left",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        icon="mdi:timer-sand",
        value_fn=lambda p: p.get("countdown_left"),
    ),
    HomerunSensorEntityDescription(
        key="status",
        name="工作状态",
        property_key="status",
        icon="mdi:state-machine",
        value_fn=lambda p: str(p.get("status", "idle")),
    ),
    HomerunSensorEntityDescription(
        key="current_task",
        name="当前任务",
        property_key="current_task",
        icon="mdi:clipboard-list",
        value_fn=lambda p: str(p.get("current_task", "")),
    ),
    HomerunSensorEntityDescription(
        key="motor_duration",
        name="电机运行时长",
        property_key="motor_duration",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        icon="mdi:engine",
        value_fn=lambda p: p.get("motor_duration"),
    ),
    HomerunSensorEntityDescription(
        key="desiccant_info",
        name="干燥剂剩余天数",
        property_key="desiccant_info",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.DAYS,
        icon="mdi:calendar-clock",
        value_fn=_desiccant_left_days,
    ),
    HomerunSensorEntityDescription(
        key="feed_plan",
        name="喂食计划",
        property_key="feed_plan",
        icon="mdi:calendar-clock-outline",
        value_fn=lambda p: len([x for x in _feed_plans(p) if x["enabled"]]),
    ),
    HomerunSensorEntityDescription(
        key="next_feed",
        name="下一餐",
        property_key="next_feed_plan",
        icon="mdi:clock-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_next_feed,
    ),
    HomerunSensorEntityDescription(
        key="exception_messages",
        name="异常报警",
        property_key="exception_messages",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="条",
        icon="mdi:alert-circle",
        value_fn=lambda p: len(p.get("exception_messages") or []),
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Homerun sensor entities."""
    coordinator: HomerunDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: List[HomerunSensor] = []
    if coordinator.data:
        for serial, dev_data in coordinator.data.items():
            dev = dev_data.get("device", {})
            props = dev_data.get("properties", {})
            thing_model = coordinator.client.get_device_thing_model(dev)
            model_props = {
                p.get("identifier")
                for p in thing_model.get("properties", [])
                if isinstance(p, dict)
            }
            for desc in SENSOR_DESCRIPTIONS:
                # Strictly check if property is supported by device
                if desc.property_key in props or desc.property_key in model_props:
                    entities.append(HomerunSensor(coordinator, serial, desc))

    async_add_entities(entities)


class HomerunSensor(HomerunBaseEntity, SensorEntity):
    """Representation of a Homerun sensor."""

    entity_description: HomerunSensorEntityDescription

    def __init__(
        self,
        coordinator: HomerunDataUpdateCoordinator,
        serial: str,
        description: HomerunSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the value reported by the sensor."""
        return self.entity_description.value_fn(self.properties)

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        """Expose extra detail for list-like sensors."""
        key = self.entity_description.key
        if key == "feed_plan":
            plans = _feed_plans(self.properties)
            return {
                "plans": [{k: v for k, v in x.items() if not k.startswith("_")} for x in plans],
                "summary": "、".join(f"{x['time']}×{x['portion']}" for x in plans if x["enabled"]),
            }
        if key == "next_feed":
            plan = _parse_plan(self.properties.get("next_feed_plan"))
            return {"portion": plan["portion"]} if plan else {}
        if key == "desiccant_info":
            info = self.properties.get("desiccant_info")
            if isinstance(info, dict):
                out = {}
                for k in ("expire_timestamp", "replace_timestamp"):
                    if info.get(k):
                        out[k.replace("_timestamp", "")] = dt_util.as_local(
                            dt_util.utc_from_timestamp(float(info[k]))
                        ).isoformat()
                return out
            return {}
        if key != "exception_messages":
            return {}

        items = self.properties.get("exception_messages") or []
        messages = [
            str(item.get("detailsTopDes"))
            for item in items
            if isinstance(item, dict) and item.get("detailsTopDes")
        ]
        return {
            "messages": messages,
            "warnings": items,
        }
