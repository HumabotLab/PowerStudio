"""协议和串口错误。"""


class ProtocolError(ValueError):
    """帧内容或工程值不符合 AX PP300 协议。"""


class TransportError(ConnectionError):
    """串口打开或读写失败。"""
