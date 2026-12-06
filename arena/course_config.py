"""学生本地调试使用的比赛配置。"""

from __future__ import annotations

from dataclasses import dataclass


COOPERATION = "c"
BETRAYAL = "b"
MISSING = "m"


@dataclass(frozen=True)
class GameConfig:
    """一届比赛中不会改变的规则。"""

    rounds: int = 8
    turns_per_match: int = 25
    history_length: int = 20
    mask_history: bool = True
    cooperation: str = COOPERATION
    betrayal: str = BETRAYAL
    missing: str = MISSING
    error_fallback: str = COOPERATION

    def __post_init__(self) -> None:
        if self.rounds <= 0:
            raise ValueError("rounds 必须为正整数")
        if self.turns_per_match <= 0:
            raise ValueError("turns_per_match 必须为正整数")
        if self.history_length <= 0:
            raise ValueError("history_length 必须为正整数")
        symbols = {self.cooperation, self.betrayal, self.missing}
        if len(symbols) != 3 or any(len(item) != 1 for item in symbols):
            raise ValueError("合作、背叛和缺失标记必须是三个不同的单字符")
        if self.error_fallback not in (self.cooperation, self.betrayal):
            raise ValueError("error_fallback 必须是合作或背叛")


DEFAULT_CONFIG = GameConfig()
DEFAULT_DECISION_TIMEOUT_SECONDS = 0.5


def build_payoff_table(config: GameConfig = DEFAULT_CONFIG) -> tuple[tuple[int, int, int, int], ...]:
    """生成每回合收益表。

    每行依次是：
    (背叛诱惑 T, 受骗损失 S, 共同合作奖励 R, 共同背叛惩罚 P)。
    """

    rows: list[tuple[int, int, int, int]] = []
    for turn in range(config.turns_per_match):
        delta = turn // 10
        rows.append((4 + delta, -6 - delta, 2 + delta, -1 - delta))
    return tuple(rows)
