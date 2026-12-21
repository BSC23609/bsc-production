from app.calc import (check_balance, child_batch_names, line_weight, piece_weight, price_per_ton, r3, slit_weight,
                      weight_deviation_pct)


def test_formula_matches_real_sap_batches():
    # JW-011997 (10 x 1250), weights recorded in SAP: 2500x24 = 5.981, 5000x11 = 5.424, 6300x16 = 9.941
    assert line_weight(10, 1250, 2500, 24) == 5.925
    assert line_weight(10, 1250, 5000, 11) == 5.431
    assert line_weight(10, 1250, 6300, 16) == 9.954
    assert abs(weight_deviation_pct(5.424, 5.431)) < 0.2


def test_brd_example_plate():
    assert r3(piece_weight(6, 1500, 2500)) == 0.178
    assert piece_weight(0, 1500, 2500) == 0


def test_round_total_not_per_piece():
    # 100 pieces: rounding each piece first would drift
    assert line_weight(6, 1500, 2500, 100) == 17.775
    assert r3(r3(piece_weight(6, 1500, 2500)) * 100) == 17.8


def test_slit_weight():
    assert slit_weight(20, 300, 1500) == 4.0


def test_price_per_ton_from_batch():
    # HRC000000000031 JW-011997-C: Balance 538285.45 on 8.551 t
    assert price_per_ton(538285.45, 8.551) == 62950.0
    assert price_per_ton(None, 0, 376503.95, 5.981) == 62950.0
    assert price_per_ton(None, 0) == 0.0


def test_child_batch_names():
    assert child_batch_names("JW-011997", 3) == ["JW-011997-A", "JW-011997-B", "JW-011997-C"]
    assert child_batch_names("JW-011997", 2, {"JW-011997-A"}) == ["JW-011997-B", "JW-011997-C"]
    assert child_batch_names("JW-011997-A", 2) == ["JW-011997-A1", "JW-011997-A2"]
    assert child_batch_names("JW-011997-A1", 1) == ["JW-011997-A1-A"]
    names = child_batch_names("X", 28)
    assert names[25] == "X-Z" and names[26] == "X-AA"


def test_balance():
    assert check_balance(9.941, 9.941) == (True, 0.0)
    assert check_balance(10, 9.5) == (False, 0.5)
