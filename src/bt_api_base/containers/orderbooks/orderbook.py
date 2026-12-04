"""，。"""

from __future__ import annotations

from typing import Any

from bt_api_base._compat import Self
from bt_api_base.containers.auto_init_mixin import AutoInitMixin


class OrderBookData(AutoInitMixin):
    """"""

    def __init__(self, order_book_info: Any, has_been_json_encoded: bool = False) -> None:
        """__init__ method"""
        self.event = "OrderBookEvent"
        self.order_book_info = order_book_info
        self.has_been_json_encoded = has_been_json_encoded
        self.exchange_name: str | None = None
        self.symbol_name: str | None = None
        self.asset_type: str | None = None
        self.order_book_data: Any = order_book_info if has_been_json_encoded else None
        self.local_update_time: float | None = None
        self.server_time: float | None = None
        self.order_book_symbol_name: str | None = None
        self.bid_price_list: list[float] | None = None
        self.ask_price_list: list[float] | None = None
        self.bid_volume_list: list[float] | None = None
        self.ask_volume_list: list[float] | None = None
        self.bid_trade_nums: list[int] | None = None
        self.ask_trade_nums: list[int] | None = None
        self.all_data: dict[str, Any] | None = None

    def init_data(self) -> None | Self:
        """init_data method"""
        raise NotImplementedError

    def get_event(self) -> str:
        """get_event method"""
        return self.event

    def get_all_data(self) -> dict[str, Any]:
        """get_all_data method"""
        if self.all_data is None:
            self.all_data = {
                "exchange_name": self.exchange_name,
                "symbol_name": self.symbol_name,
                "asset_type": self.asset_type,
                "order_book_symbol_name": self.order_book_symbol_name,
                "local_update_time": self.local_update_time,
                "server_time": self.server_time,
                "bid_price_list": list(self.bid_price_list)
                if isinstance(self.bid_price_list, list)
                else self.bid_price_list,
                "ask_price_list": list(self.ask_price_list)
                if isinstance(self.ask_price_list, list)
                else self.ask_price_list,
                "bid_volume_list": list(self.bid_volume_list)
                if isinstance(self.bid_volume_list, list)
                else self.bid_volume_list,
                "ask_volume_list": list(self.ask_volume_list)
                if isinstance(self.ask_volume_list, list)
                else self.ask_volume_list,
                "bid_trade_nums": list(self.bid_trade_nums)
                if isinstance(self.bid_trade_nums, list)
                else self.bid_trade_nums,
                "ask_trade_nums": list(self.ask_trade_nums)
                if isinstance(self.ask_trade_nums, list)
                else self.ask_trade_nums,
            }
        return {
            key: list(val) if isinstance(val, list) else val
            for key, val in self.all_data.items()
        }

    def get_exchange_name(self) -> str:
        """get_exchange_name method"""
        raise NotImplementedError

    def get_local_update_time(self) -> float | None:
        """get_local_update_time method"""
        raise NotImplementedError

    def get_symbol_name(self) -> str | None:
        """get_symbol_name method"""
        raise NotImplementedError

    def get_asset_type(self) -> str | None:
        """get_asset_type method"""
        raise NotImplementedError

    def get_server_time(self) -> float | None:
        """get_server_time method"""
        raise NotImplementedError

    def get_bid_price_list(self) -> list[float] | None:
        """get_bid_price_list method"""
        raise NotImplementedError

    def get_ask_price_list(self) -> list[float] | None:
        """get_ask_price_list method"""
        raise NotImplementedError

    def get_bid_volume_list(self) -> list[float] | None:
        """get_bid_volume_list method"""
        raise NotImplementedError

    def get_ask_volume_list(self) -> list[float] | None:
        """get_ask_volume_list method"""
        raise NotImplementedError

    def get_bid_trade_nums(self) -> list[int] | None:
        """get_bid_trade_nums method"""
        raise NotImplementedError

    def get_ask_trade_nums(self) -> list[int] | None:
        """get_ask_trade_nums method"""
        raise NotImplementedError

    def __str__(self) -> str:
        raise NotImplementedError

    def __repr__(self) -> str:
        raise NotImplementedError
