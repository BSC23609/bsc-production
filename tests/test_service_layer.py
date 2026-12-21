import json

from app.sap.service_layer import build_batch_body, parse_batch_response


def test_batch_body_is_one_changeset():
    ctype, body = build_batch_body([("gi", {"a": 1}), ("gr", {"b": 2})], "/b1s/v1")
    assert ctype.startswith("multipart/mixed;boundary=batch_")
    assert body.count("POST /b1s/v1/InventoryGenExits") == 1
    assert body.count("POST /b1s/v1/InventoryGenEntries") == 1
    assert body.count("Content-Type: multipart/mixed;boundary=changeset_") == 1
    assert "\r\n" in body


SUCCESS = """--batchresponse_1
Content-Type: multipart/mixed;boundary=changesetresponse_1

--changesetresponse_1
Content-Type: application/http
Content-Transfer-Encoding: binary
Content-ID: 1

HTTP/1.1 201 Created
Content-Type: application/json;odata=minimalmetadata;charset=utf-8

{"DocEntry": 6012, "DocNum": 5002343, "Comments": "Goods Issue from WIP {x} [PRD-WIP-1]"}
--changesetresponse_1
Content-Type: application/http
Content-Transfer-Encoding: binary
Content-ID: 2

HTTP/1.1 201 Created
Content-Type: application/json

{"DocEntry": 5842, "DocNum": 2102209, "DocumentLines": [{"LineNum": 0}]}
--changesetresponse_1--
--batchresponse_1--
"""

FAIL = """--batchresponse_2
Content-Type: application/http
Content-Transfer-Encoding: binary

HTTP/1.1 400 Bad Request
Content-Type: application/json

{"error": {"code": -10, "message": {"lang": "en-us", "value": "Quantity falls into negative inventory"}}}
--batchresponse_2--
"""


def test_parse_success():
    res = parse_batch_response(SUCCESS)
    assert [c for c, _ in res] == [201, 201]
    assert res[0][1]["DocNum"] == 5002343
    assert res[1][1]["DocEntry"] == 5842


def test_parse_failure():
    res = parse_batch_response(FAIL)
    assert res[0][0] == 400
    assert res[0][1]["error"]["message"]["value"].startswith("Quantity falls")
