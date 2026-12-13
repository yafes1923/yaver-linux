"""Conservative local credit accounting. The server balance is tracked separately."""
from .exa_budget import ExaBudget
from .tavily import CREDITS


class TavilyBudget(ExaBudget):
    provider = 'Tavily'
    costs = CREDITS

    def _limits(self):
        return 1000, 800

    def status(self):
        result = super().status()
        used = round(result.pop('estimatedDollars') * 1000)
        return dict(result, used=used, remaining=1000-used, total=1000)
