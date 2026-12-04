"""，。"""

from __future__ import annotations

from enum import Enum
from typing import Any

from bt_api_base._compat import Self
from bt_api_base.containers.auto_init_mixin import AutoInitMixin


class OrderStatus(Enum):
    """Class OrderStatus"""

    SUBMITTED = "submitted"
    ACCEPTED = "new"
    PARTIAL = "partially_filled"
    COMPLETED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    MARGIN = "margin"
    EXPIRED = "expired"
    MMP_CANCELED = "mmp_canceled"
    EXPIRED_IN_MATCH = "expired_in_match"
    UNKNOWN = "unknown"

    LIVE = ACCEPTED
    PARTIALLY_FILLED = PARTIAL
    FILLED = COMPLETED

    def __str__(self) -> str:
        return self.value

    @classmethod
    def get_static_dict(cls) -> dict[str, OrderStatus]:
        """Return canonical case-complete lookup table for OrderStatus."""
        return {
            "SUBMITTED": cls.SUBMITTED,
            "submitted": cls.SUBMITTED,
            "ACCEPTED": cls.ACCEPTED,
            "accepted": cls.ACCEPTED,
            "NEW": cls.ACCEPTED,
            "new": cls.ACCEPTED,
            "LIVE": cls.ACCEPTED,
            "live": cls.ACCEPTED,
            "PARTIAL": cls.PARTIAL,
            "partial": cls.PARTIAL,
            "PARTIALLY_FILLED": cls.PARTIAL,
            "partially_filled": cls.PARTIAL,
            "COMPLETED": cls.COMPLETED,
            "completed": cls.COMPLETED,
            "FILLED": cls.COMPLETED,
            "filled": cls.COMPLETED,
            "CANCELED": cls.CANCELED,
            "canceled": cls.CANCELED,
            "CANCELLED": cls.CANCELED,
            "cancelled": cls.CANCELED,
            "REJECTED": cls.REJECTED,
            "rejected": cls.REJECTED,
            "MARGIN": cls.MARGIN,
            "margin": cls.MARGIN,
            "EXPIRED": cls.EXPIRED,
            "expired": cls.EXPIRED,
            "MMP_CANCELED": cls.MMP_CANCELED,
            "mmp_canceled": cls.MMP_CANCELED,
            "MMP_CANCELLED": cls.MMP_CANCELED,
            "mmp_cancelled": cls.MMP_CANCELED,
            "EXPIRED_IN_MATCH": cls.EXPIRED_IN_MATCH,
            "expired_in_match": cls.EXPIRED_IN_MATCH,
            "UNKNOWN": cls.UNKNOWN,
            "unknown": cls.UNKNOWN,
        }

    @classmethod
    def from_value(cls, status_value: OrderStatus | str | None) -> OrderStatus:
        """Resolve an exchange or wire status value into OrderStatus."""
        if status_value is None:
            return cls.UNKNOWN
        if isinstance(status_value, cls):
            return status_value
        if not isinstance(status_value, str):
            raise ValueError(f"Invalid order status value: {status_value}")
        static_dict = cls.get_static_dict()
        resolved = static_dict.get(status_value)
        if resolved is None:
            resolved = static_dict.get(status_value.strip())
        if resolved is None:
            raise ValueError(f"Invalid order status value: {status_value}")
        return resolved


class OrderData(AutoInitMixin):
    """"""

    def __init__(self, order_info: Any, has_been_json_encoded: bool = False) -> None:
        """__init__ method"""
        self.event = "OrderEvent"
        self.order_info = order_info
        self.has_been_json_encoded = has_been_json_encoded
        self.exchange_name: str | None = None
        self.symbol_name: str | None = None
        self.asset_type: str | None = None
        self.local_update_time: float | None = None
        self.order_data: Any = order_info if has_been_json_encoded else None
        self.server_time: float | None = None
        self.trade_id: str | None = None
        self.client_order_id: str | None = None
        self.cum_quote: float | None = None
        self.executed_qty: float | None = None
        self.order_id: str | None = None
        self.order_size: float | None = None
        self.order_price: float | None = None
        self.reduce_only: bool | None = None
        self.order_side: str | None = None
        self.order_status: OrderStatus | str | None = None
        self.order_symbol_name: str | None = None
        self.order_time_in_force: str | None = None
        self.order_type: str | None = None
        self.order_avg_price: float | None = None
        self.origin_order_type: str | None = None
        self.position_side: str | None = None
        self.trailing_stop_price: float | None = None
        self.trailing_stop_trigger_price: float | None = None
        self.trailing_stop_callback_rate: float | None = None
        self.trailing_stop_trigger_price_type: str | None = None
        self.stop_loss_price: float | None = None
        self.stop_loss_trigger_price: float | None = None
        self.stop_loss_trigger_price_type: str | None = None
        self.take_profit_price: float | None = None
        self.take_profit_trigger_price: float | None = None
        self.take_profit_trigger_price_type: str | None = None
        self.close_position: bool | None = None
        self.order_offset: str | None = None
        self.order_exchange_id: str | None = None
        self.all_data: dict[str, Any] | None = None

    def get_event(self) -> str:
        """#"""
        return self.event

    def init_data(self) -> None | Self:
        """init_data method"""
        raise NotImplementedError

    def get_all_data(self) -> dict[str, Any]:
        """get_all_data method"""
        if self.all_data is None:
            self.all_data = {
                "exchange_name": self.exchange_name,
                "symbol_name": self.symbol_name,
                "asset_type": self.asset_type,
                "local_update_time": self.local_update_time,
                "server_time": self.server_time,
                "trade_id": self.trade_id,
                "client_order_id": self.client_order_id,
                "cum_quote": self.cum_quote,
                "executed_qty": self.executed_qty,
                "order_id": self.order_id,
                "order_size": self.order_size,
                "order_price": self.order_price,
                "reduce_only": self.reduce_only,
                "order_side": self.order_side,
                "order_status": self.order_status.value
                if isinstance(self.order_status, OrderStatus)
                else self.order_status,
                "order_symbol_name": self.order_symbol_name,
                "order_time_in_force": self.order_time_in_force,
                "order_type": self.order_type,
                "order_avg_price": self.order_avg_price,
                "origin_order_type": self.origin_order_type,
                "position_side": self.position_side,
                "trailing_stop_price": self.trailing_stop_price,
                "trailing_stop_trigger_price": self.trailing_stop_trigger_price,
                "trailing_stop_callback_rate": self.trailing_stop_callback_rate,
                "trailing_stop_trigger_price_type": self.trailing_stop_trigger_price_type,
                "stop_loss_price": self.stop_loss_price,
                "stop_loss_trigger_price": self.stop_loss_trigger_price,
                "stop_loss_trigger_price_type": self.stop_loss_trigger_price_type,
                "take_profit_price": self.take_profit_price,
                "take_profit_trigger_price": self.take_profit_trigger_price,
                "take_profit_trigger_price_type": self.take_profit_trigger_price_type,
                "close_position": self.close_position,
                "order_offset": self.order_offset,
                "order_exchange_id": self.order_exchange_id,
            }
        # Return a copy: the cache is shared by every reader of a published
        # container and must not be mutated through the result (contract v1).
        return dict(self.all_data)

    def get_exchange_name(self) -> str:
        """#"""
        raise NotImplementedError

    def get_asset_type(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_symbol_name(self) -> str | None:
        """# symbol"""
        raise NotImplementedError

    def get_server_time(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_local_update_time(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_trade_id(self) -> str | None:
        """# id"""
        raise NotImplementedError

    def get_client_order_id(self) -> str | None:
        """# ID"""
        raise NotImplementedError

    def get_cum_quote(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_executed_qty(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_order_id(self) -> str | None:
        """# id"""
        raise NotImplementedError

    def get_order_size(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_order_price(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_reduce_only(self) -> bool | None:
        """#"""
        raise NotImplementedError

    def get_order_side(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_order_status(self) -> OrderStatus | str | None:
        """#"""
        raise NotImplementedError

    def get_order_symbol_name(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_order_time_in_force(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_order_type(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_order_avg_price(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_origin_order_type(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_position_side(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_trailing_stop_price(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_trailing_stop_trigger_price(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_trailing_stop_callback_rate(self) -> float | None:
        """#"""
        raise NotImplementedError

    def get_trailing_stop_trigger_price_type(self) -> str | None:
        """#"""
        raise NotImplementedError

    def get_stop_loss_price(self) -> float | None:
        """get_stop_loss_price method"""
        raise NotImplementedError

    def get_stop_loss_trigger_price(self) -> float | None:
        """get_stop_loss_trigger_price method"""
        raise NotImplementedError

    def get_stop_loss_trigger_price_type(self) -> str | None:
        """get_stop_loss_trigger_price_type method"""
        raise NotImplementedError

    def get_take_profit_price(self) -> float | None:
        """get_take_profit_price method"""
        raise NotImplementedError

    def get_take_profit_trigger_price(self) -> float | None:
        """get_take_profit_trigger_price method"""
        raise NotImplementedError

    def get_take_profit_trigger_price_type(self) -> str | None:
        """get_take_profit_trigger_price_type method"""
        raise NotImplementedError

    def get_close_position(self) -> bool | None:
        """# ;"""
        raise NotImplementedError

    def get_order_offset(self) -> str | None:
        """# : open / close / close_today / close_yesterday"""
        return None

    def get_order_exchange_id(self) -> str | None:
        """# ,  'CFFEX', 'SHFE', 'SMART'"""
        return None

    def __str__(self) -> str:
        raise NotImplementedError

    def __repr__(self) -> str:
        raise NotImplementedError
