import ctypes
from enum import IntEnum

# --- Binary Protocol Constants ---
# These sizes must match the C++ / Hardware implementation exactly.
VAS_ID_SIZE = 32
MAX_OUTPUT_ZONE_V200 = 16
MAX_CLIP_NAME_SIZE_V200 = 64
MAX_OBJECT_INFO_SIZE_V200 = 32
EVENT_MSG_SIZE_V200 = 32
EVENT_ACTION_SIZE_V200 = 256

class EventOutput_v200(ctypes.BigEndianStructure):
    """
    Python mapping of the C-language structure for the VA Event Header.
    We use BigEndianStructure because the network protocol sends multi-byte 
    integers in 'Network Byte Order' (Most Significant Byte first).
    """
    _pack_ = 1  # Ensures no memory padding between fields
    _fields_ = [
        ("_vasID", ctypes.c_char * VAS_ID_SIZE),
        ("channelID", ctypes.c_int16),
        ("appID", ctypes.c_int32),
        ("eventID", ctypes.c_int16),
        ("numZones", ctypes.c_int32),
        ("zoneId", ctypes.c_int32 * MAX_OUTPUT_ZONE_V200),
        ("clipSize", ctypes.c_int32),
        ("_clipName", ctypes.c_char * MAX_CLIP_NAME_SIZE_V200),
        ("instanceId", ctypes.c_int64),
        ("stTimeStamp", ctypes.c_int64),
        ("endTimeStamp", ctypes.c_int64),
        ("eventPriority", ctypes.c_uint16),
        ("_objectInfo", ctypes.c_char * MAX_OBJECT_INFO_SIZE_V200),
        ("_eventMsg", ctypes.c_char * EVENT_MSG_SIZE_V200),
        ("_eventAction", ctypes.c_char * EVENT_ACTION_SIZE_V200),
        ("resultFlag", ctypes.c_uint8),
        ("objectProperty1", ctypes.c_uint8),
        ("objectProperty2", ctypes.c_uint8),
        ("objectProperty3", ctypes.c_uint8),
        ("objectProperty4", ctypes.c_uint8),
        ("noOfSnaps", ctypes.c_int32),
    ]

    # Helper properties to decode C-strings into clean Python strings
    @property
    def vasID(self) -> str:
        return self._vasID.decode("utf-8").strip('\x00')

    @property
    def clipName(self) -> str:
        return self._clipName.decode("utf-8").strip('\x00')

    @property
    def objectInfo(self) -> str:
        return self._objectInfo.decode("utf-8").strip('\x00')

    @property
    def eventMsg(self) -> str:
        return self._eventMsg.decode("utf-8").strip('\x00')

    @property
    def eventAction(self) -> str:
        return self._eventAction.decode("utf-8").strip('\x00')


class EventInfo(ctypes.BigEndianStructure):
    """
    Detailed event information (bounding boxes and timestamps).
    Sent as part of the 'extra' data payload.
    """
    _pack_ = 1
    _fields_ = [
        ("topLeftCol", ctypes.c_int16),
        ("topLeftRow", ctypes.c_int16),
        ("buttomRightCol", ctypes.c_int16),
        ("buttomRightRow", ctypes.c_int16),
        ("evidenceTimeStamp_1", ctypes.c_int64),
        ("topLeftCol_1", ctypes.c_int16),
        ("topLeftRow_1", ctypes.c_int16),
        ("buttomRightCol_1", ctypes.c_int16),
        ("buttomRightRow_1", ctypes.c_int16),
        ("evidenceTimeStamp_2", ctypes.c_int64),
        ("topLeftCol_2", ctypes.c_int16),
        ("topLeftRow_2", ctypes.c_int16),
        ("buttomRightCol_2", ctypes.c_int16),
        ("buttomRightRow_2", ctypes.c_int16),
        ("evidenceTimeStamp_3", ctypes.c_int64),
        ("topLeftCol_3", ctypes.c_int16),
        ("topLeftRow_3", ctypes.c_int16),
        ("buttomRightCol_3", ctypes.c_int16),
        ("buttomRightRow_3", ctypes.c_int16),
        ("rgbWidth", ctypes.c_int32),
        ("rgbHeight", ctypes.c_int32),
        ("vehicleTopLeftCol", ctypes.c_int16),
        ("vehicleTopLeftRow", ctypes.c_int16),
        ("vehicleWidth", ctypes.c_int16),
        ("vehicleHeight", ctypes.c_int16),
    ]


class EventExtraData(ctypes.BigEndianStructure):
    """
    AI Attribute information (gender, color, attire, etc.).
    This structure is usually at the end of the packet.
    """
    _pack_ = 1
    _fields_ = [
        ("objectType", ctypes.c_uint8),
        ("gender", ctypes.c_uint8),
        ("topAttireColor", ctypes.c_uint8),
        ("bottomAttireColor", ctypes.c_uint8),
        ("topType", ctypes.c_uint8),
        ("bottomType", ctypes.c_uint8),
        ("isLongSleeve", ctypes.c_uint8),
        ("isHeaddressPresent", ctypes.c_uint8),
        ("isBagPresent", ctypes.c_uint8),
        ("stuffBytes", ctypes.c_uint8 * 23), # Padding/Reserved for future use
    ]

# Enumeration for internal connection tracking
class TcpStatus(IntEnum):
    SUCCESS = 0
    WRITE_ERROR = 1
    TIMEOUT_ERROR = 2
    READ_ERROR = 3
    CONNECTION_ERROR = 4
