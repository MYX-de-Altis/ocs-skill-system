from collections import Counter
import re
import sys


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


CRT_COLUMNS = (
    "1:2", "1:1", "2:1", "3:1", "4:1", "8:1", "12:1",
    "16:1", "20:1", "28:1", "36:1", "44:1", "52:1",
)

TERRAIN_ROWS = {
    "extra close": (
        "1:2", "1:1", "2:1", "3:1", "4:1", "8:1", "12:1",
        "16:1", "20:1", "28:1", "36:1", "44:1", "52:1",
    ),
    "very close": (
        "1:3", "1:2", "1:1", "2:1", "3:1", "4:1", "6:1",
        "9:1", "12:1", "15:1", "18:1", "21:1", "24:1",
    ),
    "close": (
        "1:4", "1:3", "1:2", "1:1", "2:1", "3:1", "4:1",
        "6:1", "8:1", "10:1", "12:1", "15:1", "18:1",
    ),
    "open": (
        "1:5", "1:4", "1:3", "1:2", "1:1", "2:1", "3:1",
        "4:1", "5:1", "7:1", "9:1", "11:1", "13:1",
    ),
}

TERRAIN_LABELS = {
    "1": "open",
    "2": "close",
    "3": "very close",
    "4": "extra close",
    "ec": "extra close",
    "extra": "extra close",
    "extra close": "extra close",
    "vc": "very close",
    "very": "very close",
    "very close": "very close",
    "c": "close",
    "close": "close",
    "o": "open",
    "open": "open",
}

TERRAIN_NAMES_CN = {
    "extra close": "Extra Close",
    "very close": "Very Close",
    "close": "Close",
    "open": "Open",
}

CRT = {
    "1:2": {
        1: "AL2", 2: "AL2", 3: "AL2", 4: "AL2", 5: "AL2",
        6: "AL2", 7: "AL1o1", 8: "AL1o1", 9: "AL1o1 Do1",
        10: "AL1o1 Do1", 11: "AL1o1 Do1", 12: "AL1o1 Do1",
        13: "Ao1 Do1", 14: "Ao1 Do1", 15: "Ao1 DL1o1",
    },
    "1:1": {
        1: "AL2", 2: "AL2", 3: "AL2", 4: "AL2", 5: "AL2",
        6: "AL2", 7: "AL1o1", 8: "AL1o1 Do1", 9: "AL1o1 Do1",
        10: "AL1o1 Do1", 11: "AL1 Do1", 12: "Ao1 Do1",
        13: "Ao1 Do1", 14: "Ao1 DL1o1", 15: "Ao1 DL1o1",
    },
    "2:1": {
        1: "AL2", 2: "AL2", 3: "AL2", 4: "AL2", 5: "AL2",
        6: "AL1o1", 7: "AL1o1 Do1", 8: "AL1o1 Do1",
        9: "AL1 Do1", 10: "AL1 Do1", 11: "Ao1 Do1",
        12: "Ao1 Do1", 13: "Ao1 DL1o1", 14: "Ao1 DL1o1",
        15: "Ae4 DL1o2",
    },
    "3:1": {
        1: "AL2", 2: "AL2", 3: "AL2", 4: "AL2",
        5: "AL1o1", 6: "AL1o1 Do1", 7: "AL1o1 Do1",
        8: "AL1o1 Do1", 9: "AL1 Do1", 10: "Ao1 Do1",
        11: "Ao1 Do1", 12: "Ao1 DL1o1", 13: "Ao1 DL1o1",
        14: "Ao1 e4 DL1o2", 15: "Ae4 DL1o2",
    },
    "4:1": {
        1: "AL2", 2: "AL2", 3: "AL2", 4: "AL1o1",
        5: "AL1o1 Do1", 6: "AL1o1 Do1", 7: "AL1o1 Do1",
        8: "AL1 Do1", 9: "Ao1 Do1", 10: "Ao1 Do1",
        11: "Ao1 DL1o1", 12: "Ao1 DL1o1", 13: "Ao1 DL1o2",
        14: "Ao1 e4 DL1o2", 15: "Ae4 DL1o2",
    },
    "8:1": {
        1: "AL2", 2: "AL2", 3: "AL1o1", 4: "AL1o1 Do1",
        5: "AL1o1 Do1", 6: "AL1 Do1", 7: "AL1 Do1",
        8: "Ao1 Do1", 9: "Ao1 Do1", 10: "Ao1 DL1o1",
        11: "Ao1 DL1o1", 12: "Ao1 DL1o1", 13: "Ao1 e4 DL1o2",
        14: "Ae4 DL1o2", 15: "Ae3 DL2o2DG",
    },
    "12:1": {
        1: "AL2", 2: "AL1o1", 3: "AL1o1 Do1",
        4: "AL1o1 Do1", 5: "AL1 Do1", 6: "AL1 Do1",
        7: "Ao1 Do1", 8: "Ao1 DL1o1", 9: "Ao1 DL1o1",
        10: "Ao1 DL1o1", 11: "Ao1 DL1o1", 12: "Ao1 e4 DL1o2",
        13: "Ae4 DL1o2", 14: "Ae3 DL2o2DG", 15: "Ae3 DL2o2DG",
    },
    "16:1": {
        1: "AL1o1", 2: "AL1o1 Do1", 3: "AL1o1 Do1",
        4: "AL1 Do1", 5: "AL1 Do1", 6: "Ao1 Do1",
        7: "Ao1 DL1o1", 8: "Ao1 DL1o1", 9: "Ao1 DL1o1",
        10: "Ao1 e4 DL1o2", 11: "Ae4 DL1o2", 12: "Ae4 DL1o2",
        13: "Ae3 DL2o2DG", 14: "Ae3 DL2o2DG", 15: "Ae2 DL2o3DG",
    },
    "20:1": {
        1: "AL1o1 Do1", 2: "AL1o1 Do1", 3: "AL1 Do1",
        4: "AL1 Do1", 5: "Ao1 Do1", 6: "Ao1 DL1o1",
        7: "Ao1 DL1o1", 8: "Ao1 DL1o1", 9: "Ao1 e4 DL1o2",
        10: "Ae4 DL1o2", 11: "Ae4 DL1o2", 12: "Ae3 DL2o2DG",
        13: "Ae3 DL2o2DG", 14: "Ae3 DL2o2DG", 15: "Ae2 DL2o3DG",
    },
    "28:1": {
        1: "AL1o1 Do1", 2: "AL1 Do1", 3: "AL1 Do1",
        4: "Ao1 Do1", 5: "Ao1 DL1o1", 6: "Ao1 DL1o1",
        7: "Ao1 DL1o1", 8: "Ao1 e4 DL1o2", 9: "Ae4 DL1o2",
        10: "Ae4 DL1o2", 11: "Ae3 DL2o2DG", 12: "Ae3 DL2o2DG",
        13: "Ae3 DL2o3DG", 14: "Ae2 DL2o3DG", 15: "Ae2 DL2o3DG",
    },
    "36:1": {
        1: "AL1 Do1", 2: "AL1 Do1", 3: "Ao1 DL1o1",
        4: "Ao1 DL1o1", 5: "Ao1 DL1o1", 6: "Ao1 DL1o1",
        7: "Ao1 e4 DL1o2", 8: "Ae4 DL1o2", 9: "Ae4 DL1o2",
        10: "Ae3 DL2o2DG", 11: "Ae3 DL2o2DG", 12: "Ae3 DL2o3DG",
        13: "Ae3 DL2o3DG", 14: "Ae2 DL2o3DG", 15: "Ae2 DL2o3DG",
    },
    "44:1": {
        1: "AL1 Do1", 2: "Ao1 DL1o1", 3: "Ao1 DL1o1",
        4: "Ao1 DL1o1", 5: "Ao1 e4 DL1o2", 6: "Ae4 DL1o2",
        7: "Ae4 DL1o2", 8: "Ae4 DL1o2", 9: "Ae3 DL2o2DG",
        10: "Ae3 DL2o2DG", 11: "Ae3 DL2o2DG", 12: "Ae2 DL2o3DG",
        13: "Ae2 DL2o3DG", 14: "Ae2 DL2o3DG", 15: "Ae2 DL2o3DG",
    },
    "52:1": {
        1: "AL1 DL1o1", 2: "Ao1 DL1o1", 3: "Ao1 DL1o1",
        4: "Ao1 e4 DL1o2", 5: "Ae4 DL1o2", 6: "Ae4 DL1o2",
        7: "Ae3 DL2o2DG", 8: "Ae3 DL2o2DG", 9: "Ae3 DL2o2DG",
        10: "Ae2 DL2o3DG", 11: "Ae2 DL2o3DG", 12: "Ae2 DL2o3DG",
        13: "Ae2 DL2o3DG", 14: "Ae2 DL2o3DG", 15: "Ae2 DL2o3DG",
    },
}

DICE_2D6 = Counter(a + b for a in range(1, 7) for b in range(1, 7))
DICE_1D6 = Counter(range(1, 7))

ABOVE_EVEN_ODDS = (52, 44, 36, 28, 20, 16, 12, 8, 4, 3, 2)
BELOW_EVEN_ODDS = (2, 3, 4, 5)

BARRAGE_COLUMNS = (
    "1 or less", "2", "3-4", "5-7", "8-11", "12-16",
    "17-24", "25-40", "41-68", "69-116", "117+",
)

BARRAGE_TABLE = {
    2:  ("-", "-", "-", "-", "-", "-", "-", "-", "-", "DG", "DG"),
    3:  ("-", "-", "-", "-", "-", "-", "-", "-", "DG", "DG", "DG"),
    4:  ("-", "-", "-", "-", "-", "-", "-", "DG", "DG", "DG", "DG"),
    5:  ("-", "-", "-", "-", "-", "-", "DG", "DG", "DG", "DG", "[1/2]"),
    6:  ("-", "-", "-", "-", "-", "DG", "DG", "DG", "DG", "[1/2]", "[1/2]"),
    7:  ("-", "-", "-", "-", "DG", "DG", "DG", "DG", "[1/2]", "[1/2]", "1/2"),
    8:  ("-", "-", "-", "DG", "DG", "DG", "DG", "[1/2]", "[1/2]", "1/2", "1/2"),
    9:  ("-", "-", "DG", "DG", "DG", "[1/2]", "[1/2]", "[1/2]", "1/2", "1/2", "1/2"),
    10: ("-", "DG", "DG", "DG", "[1/2]", "[1/2]", "1/2", "1/2", "1/2", "1", "1"),
    11: ("DG", "DG", "DG", "1/2", "1/2", "1/2", "1/2", "1/2", "1", "1", "2"),
    12: ("DG", "1/2", "1/2", "1/2", "1/2", "1", "1", "1", "1", "2", "3"),
}

MISSION_LOSS_TABLE = {
    1: (0, 0, 0, 0, 0, 0),
    2: (0, 0, 0, 1, 1, 1),
    3: (0, 0, 1, 1, 2, 2),
    4: (0, 1, 2, 3, "W", "S"),
}


def ask_strength(prompt):
    while True:
        raw = input(prompt).strip()
        try:
            value = float(raw)
        except ValueError:
            print("请输入数字，例如 10 或 12.5。")
            continue
        if value <= 0:
            print("数值必须大于 0。")
            continue
        return value


def ask_int(prompt):
    while True:
        raw = input(prompt).strip()
        try:
            return int(raw)
        except ValueError:
            print("请输入整数。")


def ask_yes_no(prompt):
    while True:
        raw = input(prompt).strip().lower()
        if raw in {"y", "yes", "是", "正常", ""}:
            return True
        if raw in {"n", "no", "否", "不是", "非正常"}:
            return False
        print("请输入 y/是 或 n/否。")


def ask_terrain():
    print("地形类型：1=Open, 2=Close, 3=Very Close, 4=Extra Close")
    while True:
        raw = input("请选择地形类型 [1-4]: ").strip().lower()
        terrain = TERRAIN_LABELS.get(raw)
        if terrain is not None:
            return terrain
        print("请输入 1、2、3、4，或 extra close / very close / close / open。")


def odds_ratio(label):
    left, right = label.split(":")
    return int(left) / int(right)


def odds_threshold(label):
    left, right = label.split(":")
    left = int(left)
    right = int(right)

    if left == 1 and right == 1:
        return ">", 1 / 1.5
    if right == 1:
        return ">=", left - 0.5
    return ">", 1 / (right + 0.5)


def odds_reached(ratio, label):
    operator, threshold = odds_threshold(label)
    if operator == ">":
        return ratio > threshold
    return ratio >= threshold


def terrain_crt_column(attacker_strength, defender_strength, terrain):
    ratio = attacker_strength / defender_strength
    terrain_row = TERRAIN_ROWS[terrain]

    for index in range(len(terrain_row) - 1, -1, -1):
        odds = terrain_row[index]
        if odds_reached(ratio, odds):
            return odds, CRT_COLUMNS[index]

    return None, None


def rounded_odds(attacker_strength, defender_strength):
    ratio = attacker_strength / defender_strength

    for odds in ABOVE_EVEN_ODDS:
        if ratio >= odds - 0.5:
            return f"{odds}:1"

    if ratio > 1 / 1.5:
        return "1:1"

    for inverse_odds in BELOW_EVEN_ODDS:
        if ratio > 1 / (inverse_odds + 0.5):
            return f"1:{inverse_odds}"

    return None


def minimum_attack_strengths(defender_strength):
    return (
        ("1:2", ">", defender_strength / 2.5),
        ("1:1", ">", defender_strength / 1.5),
        ("2:1", ">=", defender_strength * 1.5),
        ("3:1", ">=", defender_strength * 2.5),
        ("4:1", ">=", defender_strength * 3.5),
    )


def clamp_roll(roll):
    return min(15, max(1, roll))


def barrage_column_index(strength):
    if strength <= 1:
        return 0
    if strength <= 2:
        return 1
    if strength <= 4:
        return 2
    if strength <= 7:
        return 3
    if strength <= 11:
        return 4
    if strength <= 16:
        return 5
    if strength <= 24:
        return 6
    if strength <= 40:
        return 7
    if strength <= 68:
        return 8
    if strength <= 116:
        return 9
    return 10


def shifted_barrage_column_index(strength, column_shift):
    base = barrage_column_index(strength)
    return min(len(BARRAGE_COLUMNS) - 1, max(0, base + column_shift))


def reduce_ship_to_shore_barrage_result(result):
    if result in {"1/2", "[1/2]"}:
        return "DG"
    if result == "1":
        return "1/2"
    if result == "2":
        return "1"
    return result


def barrage_loss_expectation_for_result(result, bracket_half_as_dg=False):
    if result == "1/2":
        return 0.5
    if result == "[1/2]":
        return 0.0 if bracket_half_as_dg else 0.5
    if result in {"1", "2", "3"}:
        return float(result)
    return 0.0


def barrage_probabilities(strength, column_shift=0, bracket_half_as_dg=False, ship_to_shore=False):
    column_index = shifted_barrage_column_index(strength, column_shift)
    outcomes = Counter()
    expected_loss = 0.0

    for roll, ways in DICE_2D6.items():
        result = BARRAGE_TABLE[roll][column_index]
        if bracket_half_as_dg and result == "[1/2]":
            result = "DG"
        if ship_to_shore:
            result = reduce_ship_to_shore_barrage_result(result)
        outcomes[result] += ways
        expected_loss += barrage_loss_expectation_for_result(result, False) * ways

    return outcomes, expected_loss / 36, BARRAGE_COLUMNS[column_index]


def flak_hit_probability(enemy_air_level=0, aircraft_count=1):
    modifier = enemy_air_level + (1 if aircraft_count >= 3 else 0)
    hit_ways = count_2d6_ge(11 - modifier)
    return hit_ways / 36, hit_ways


def mission_loss_aircraft_index(aircraft_values, roll):
    aircraft_count = len(aircraft_values)
    result = MISSION_LOSS_TABLE[aircraft_count][roll - 1]
    if result == "W":
        return min(range(aircraft_count), key=lambda index: (aircraft_values[index], index))
    if result == "S":
        return max(range(aircraft_count), key=lambda index: (aircraft_values[index], -index))
    return result


def air_barrage_probabilities(
    aircraft_values,
    damaged_values,
    column_shift=0,
    enemy_air_level=0,
    ship_to_shore=False,
):
    aircraft_count = len(aircraft_values)
    hit_probability, hit_ways = flak_hit_probability(enemy_air_level, aircraft_count)
    no_hit_ways = 36 - hit_ways
    outcomes = Counter()
    expected_loss = 0.0
    aircraft_loss = Counter()
    total_weight = 0

    no_hit_strength = sum(aircraft_values)
    no_hit_outcomes, no_hit_expected, no_hit_column = barrage_probabilities(
        no_hit_strength, column_shift, True, ship_to_shore
    )
    for result, ways in no_hit_outcomes.items():
        weight = no_hit_ways * 6 * ways
        outcomes[result] += weight
        total_weight += weight
    expected_loss += no_hit_expected * no_hit_ways * 6 * 36

    hit_columns = []
    for mission_roll in range(1, 7):
        damaged_index = mission_loss_aircraft_index(aircraft_values, mission_roll)
        aircraft_loss[damaged_index] += hit_ways
        hit_strength = sum(aircraft_values) - aircraft_values[damaged_index] + damaged_values[damaged_index]
        hit_outcomes, hit_expected, hit_column = barrage_probabilities(
            hit_strength, column_shift, True, ship_to_shore
        )
        hit_columns.append(hit_column)
        for result, ways in hit_outcomes.items():
            weight = hit_ways * ways
            outcomes[result] += weight
            total_weight += weight
        expected_loss += hit_expected * hit_ways * 36

    return {
        "outcomes": outcomes,
        "expected_loss": expected_loss / total_weight if total_weight else 0.0,
        "total_weight": total_weight,
        "flak_hit_probability": hit_probability,
        "flak_hit_ways": hit_ways,
        "flak_modifier": enemy_air_level + (1 if aircraft_count >= 3 else 0),
        "no_hit_column": no_hit_column,
        "hit_columns": hit_columns,
        "aircraft_loss": aircraft_loss,
    }


def outcome_probabilities(column, attack_rating, defense_rating):
    drm = attack_rating - defense_rating
    outcomes = Counter()

    for roll, ways in DICE_2D6.items():
        modified_roll = clamp_roll(roll + drm)
        outcomes[CRT[column][modified_roll]] += ways

    return outcomes


def shift_column(column, shift):
    index = CRT_COLUMNS.index(column)
    shifted_index = min(len(CRT_COLUMNS) - 1, max(0, index + shift))
    return CRT_COLUMNS[shifted_index]


def count_2d6_le(target):
    if target < 2:
        return 0
    if target >= 12:
        return 36
    if target <= 7:
        return target * (target - 1) // 2
    return 36 - (13 - target) * (12 - target) // 2


def count_2d6_ge(target):
    return 36 - count_2d6_le(target - 1)


def surprise_counts(attack_rating, defense_rating, regular_attack, defender_surprise_bonus=0):
    drm = attack_rating - defense_rating - defender_surprise_bonus
    defender_surprise_threshold = 5 if regular_attack else 6
    attacker_surprise_threshold = 10 if regular_attack else 9

    defender_count = count_2d6_le(defender_surprise_threshold - drm)
    attacker_count = count_2d6_ge(attacker_surprise_threshold - drm)
    none_count = 36 - defender_count - attacker_count

    return Counter({
        "attacker": attacker_count,
        "defender": defender_count,
        "none": none_count,
    })


def outcome_probabilities_with_surprise(
    column,
    attack_rating,
    defense_rating,
    regular_attack,
    defender_surprise_bonus=0,
    defender_combat_bonus=0,
):
    outcomes = Counter()
    surprise_summary = surprise_counts(attack_rating, defense_rating, regular_attack, defender_surprise_bonus)
    combat_drm = attack_rating - defense_rating - defender_combat_bonus
    total = 0

    for surprise, surprise_ways in surprise_summary.items():
        for shift_roll, shift_ways in DICE_1D6.items():
            if surprise == "attacker":
                shifted_column = shift_column(column, shift_roll)
            elif surprise == "defender":
                shifted_column = shift_column(column, -shift_roll)
            else:
                shifted_column = column

            for combat_roll, combat_ways in DICE_2D6.items():
                modified_combat_roll = clamp_roll(combat_roll + combat_drm)
                outcome = CRT[shifted_column][modified_combat_roll]
                ways = surprise_ways * shift_ways * combat_ways
                outcomes[outcome] += ways
                total += ways

    return outcomes, total, surprise_summary


def defender_result_points(outcome):
    points = 0
    for match in re.finditer(r"\bD(?:L(\d+))?o(\d+)", outcome):
        mandatory_loss = int(match.group(1) or 0)
        option_result = int(match.group(2))
        points += mandatory_loss + option_result
    return points


def defender_mandatory_result_points(outcome):
    points = 0
    for match in re.finditer(r"\bDL(\d+)o\d+", outcome):
        points += int(match.group(1))
    return points


def defender_result_point_probabilities(outcomes):
    point_totals = Counter()
    for outcome, ways in outcomes.items():
        point_totals[defender_result_points(outcome)] += ways
    return point_totals


def attacker_result_points(outcome):
    points = 0
    for match in re.finditer(r"\bAL(\d+)o(\d+)|\bAL(\d+)\b|\bAo(\d+)", outcome):
        if match.group(1) is not None:
            points += int(match.group(1)) + int(match.group(2))
        elif match.group(3) is not None:
            points += int(match.group(3))
        else:
            points += int(match.group(4))
    return points


def attacker_mandatory_result_points(outcome):
    points = 0
    for match in re.finditer(r"\bAL(\d+)(?:o\d+)?\b", outcome):
        points += int(match.group(1))
    return points


def attacker_result_point_probabilities(outcomes):
    point_totals = Counter()
    for outcome, ways in outcomes.items():
        point_totals[attacker_result_points(outcome)] += ways
    return point_totals


def exploitation_rank(outcome):
    match = re.search(r"\bAe([234])\b", outcome)
    if not match:
        return 0
    return {4: 1, 3: 2, 2: 3}[int(match.group(1))]


def outcome_attacker_favor_key(outcome):
    return (
        defender_result_points(outcome),
        defender_mandatory_result_points(outcome),
        -attacker_result_points(outcome),
        -attacker_mandatory_result_points(outcome),
        exploitation_rank(outcome),
        outcome,
    )


def exploitation_result_probabilities(outcomes):
    exact = Counter()
    for outcome, ways in outcomes.items():
        match = re.search(r"\bAe([234])\b", outcome)
        if match:
            exact[int(match.group(1))] += ways

    return {
        "e4": exact[2] + exact[3] + exact[4],
        "e3": exact[2] + exact[3],
        "e2": exact[2],
    }


def expected_defender_points(point_totals, total):
    return sum(points * ways for points, ways in point_totals.items()) / total


def defender_favorable_tail_expected_points(point_totals, total, tail_fraction):
    remaining = total * tail_fraction
    weighted_points = 0.0

    for points in sorted(point_totals):
        if remaining <= 0:
            break

        ways = min(point_totals[points], remaining)
        weighted_points += points * ways
        remaining -= ways

    return weighted_points / (total * tail_fraction)


def print_minimums(defender_strength):
    print("\n达到各比值所需的最小进攻战斗力：")
    for column, operator, strength in minimum_attack_strengths(defender_strength):
        print(f"  {column:>3}: {operator} {strength:g}")


def print_probabilities(outcomes, total=36):
    print("\n战果概率：")
    for outcome, ways in sorted(outcomes.items(), key=lambda item: outcome_attacker_favor_key(item[0])):
        print(f"  {outcome:<14} {ways:4d}/{total} = {ways / total:6.2%}")


def print_surprise_summary(summary):
    print("\n奇袭概率：")
    labels = {
        "attacker": "进攻方奇袭",
        "defender": "防守方奇袭",
        "none": "无奇袭",
    }
    for key in ("attacker", "defender", "none"):
        ways = summary[key]
        print(f"  {labels[key]:<10} {ways:2d}/36 = {ways / 36:6.2%}")


def print_defender_result_points(outcomes, total):
    point_totals = defender_result_point_probabilities(outcomes)

    print("\n防守方承受战果点数概率：")
    for points in range(0, 6):
        ways = point_totals[points]
        print(f"  {points} 点: {ways:4d}/{total} = {ways / total:6.2%}")

    print("\n防守方承受伤害期望：")
    print(f"  总体期望: {expected_defender_points(point_totals, total):.3f}")
    print(f"  后80%期望: {defender_favorable_tail_expected_points(point_totals, total, 0.80):.3f}")
    print(f"  后66%期望: {defender_favorable_tail_expected_points(point_totals, total, 0.66):.3f}")
    print(f"  后50%期望: {defender_favorable_tail_expected_points(point_totals, total, 0.50):.3f}")
    print(f"  后33%期望: {defender_favorable_tail_expected_points(point_totals, total, 0.33):.3f}")
    print(f"  后20%期望: {defender_favorable_tail_expected_points(point_totals, total, 0.20):.3f}")


def print_attacker_result_points(outcomes, total):
    point_totals = attacker_result_point_probabilities(outcomes)

    print("\n进攻方承受战果点数概率：")
    for points in range(0, 3):
        ways = point_totals[points]
        print(f"  {points} 点: {ways:4d}/{total} = {ways / total:6.2%}")


def print_exploitation_results(outcomes, total, regular_attack=True):
    if not regular_attack:
        return

    e_totals = exploitation_result_probabilities(outcomes)

    print("\n进击 e 战果概率：")
    for label in ("e4", "e3", "e2"):
        ways = e_totals[label]
        print(f"  {label}: {ways:4d}/{total} = {ways / total:6.2%}")


def main():
    print("OCS CRT 战斗计算器（当前录入 1:2 到 52:1 的 CRT 列）")
    print("说明：n:1 按 >= n-0.5 进位；1:n 按 > 1/(n+0.5) 进位。")

    while True:
        defender_strength = ask_strength("\n防守方战斗力: ")
        defender_rating = ask_int("防守方素质/Action Rating: ")
        print_minimums(defender_strength)

        attacker_strength = ask_strength("\n进攻方战斗力: ")
        attacker_rating = ask_int("进攻方素质/Action Rating: ")
        regular_attack = ask_yes_no("是否为正常战斗？[Y/n]: ")
        terrain = ask_terrain()

        odds, column = terrain_crt_column(attacker_strength, defender_strength, terrain)
        if column is None:
            lowest_odds = TERRAIN_ROWS[terrain][0]
            print(f"\n战斗比值未达到 {TERRAIN_NAMES_CN[terrain]} 地形下 {lowest_odds} 的门槛。")
        else:
            print(f"\n地形类型：{TERRAIN_NAMES_CN[terrain]}")
            print(f"地形行战斗比值：{odds}")
            print(f"实际使用 CRT 列：{column}")
            print(f"DRM = 进攻方素质 {attacker_rating} - 防守方素质 {defender_rating} = {attacker_rating - defender_rating:+d}")
            print("奇袭规则：" + ("正常战斗：<=5 防守方奇袭，>=10 进攻方奇袭" if regular_attack else "非正常战斗：<=6 防守方奇袭，>=9 进攻方奇袭"))
            outcomes, total, surprise_summary = outcome_probabilities_with_surprise(
                column, attacker_rating, defender_rating, regular_attack
            )
            print_surprise_summary(surprise_summary)
            print_probabilities(outcomes, total)
            print_defender_result_points(outcomes, total)
            print_attacker_result_points(outcomes, total)
            print_exploitation_results(outcomes, total, regular_attack)

        again = input("\n继续计算？直接回车继续，输入 q 退出: ").strip().lower()
        if again in {"q", "quit", "exit"}:
            break


if __name__ == "__main__":
    main()
