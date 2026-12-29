import base64
import hashlib

from eeds_controller.obs_protocol import (
    OP_HELLO,
    OP_IDENTIFY,
    OP_REQUEST,
    build_auth_string,
    build_identify,
    build_request,
    decode_message,
    encode_message,
)


def _expected_auth(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode("utf-8")).digest()).decode("ascii")
    return base64.b64encode(hashlib.sha256((secret + challenge).encode("utf-8")).digest()).decode("ascii")


def test_obs_v5_auth_matches_protocol_example():
    password = "supersecretpassword"
    salt = "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI="
    challenge = "+IxH4CnCiqpX1rM9scsNynZzbOe4KhDeYcTNS3PDaeY="
    expected = _expected_auth(password, salt, challenge)
    assert build_auth_string(password, salt, challenge) == expected
    assert build_auth_string("wrong", salt, challenge) != expected


def test_hello_identify_and_request_framing():
    hello = encode_message(
        OP_HELLO,
        {
            "obsStudioVersion": "30.2.2",
            "obsWebSocketVersion": "5.5.2",
            "rpcVersion": 1,
            "authentication": {
                "challenge": "+IxH4CnCiqpX1rM9scsNynZzbOe4KhDeYcTNS3PDaeY=",
                "salt": "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI=",
            },
        },
    )
    decoded = decode_message(hello)
    assert decoded["op"] == OP_HELLO
    identify = build_identify(decoded["d"], "supersecretpassword")
    assert identify["rpcVersion"] == 1
    assert identify["authentication"] == _expected_auth(
        "supersecretpassword",
        "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI=",
        "+IxH4CnCiqpX1rM9scsNynZzbOe4KhDeYcTNS3PDaeY=",
    )
    framed = decode_message(encode_message(OP_IDENTIFY, identify))
    assert framed["op"] == OP_IDENTIFY

    request_id, request = build_request("GetSceneList", request_id="abc")
    assert request_id == "abc"
    assert request["op"] == OP_REQUEST
    assert request["d"]["requestType"] == "GetSceneList"


def test_identify_without_auth_when_hello_has_no_challenge():
    identify = build_identify({"rpcVersion": 1}, None)
    assert "authentication" not in identify


def test_decode_rejects_invalid_envelope():
    try:
        decode_message('{"hello": true}')
        assert False, "expected ValueError"
    except ValueError:
        pass
