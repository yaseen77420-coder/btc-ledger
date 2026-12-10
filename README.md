# btc-ledger

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yaseen77420-coder/btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yaseen77420-coder/btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

Trend-following bot for the BTC Ledger bounty. It buys an asset (33% of total holdings) only when its 1-hour and 4-hour returns are both positive and its close sits above its 16-candle average, then rides the trend: it never exits on a single down candle. It cuts a position only if it has lost 2%+ while its 4-hour return is negative, and it exits everything if total equity falls 3% below its peak. An exact shadow ledger mirrors the harness (fills at the next open, 0.3% fee) so sizing and the drawdown guard are always computed on true holdings. If no trade has filled by step 200, one small 20% probe trade guarantees the entry counts.

## Run it

```sh
python3 -P -s main.py
```

Reads candle lines on stdin, answers one decision per line on stdout. Standard library only, no network.

---

<sub>Entered on [make.fun](https://make.fun/?ref=z921xmhh&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
