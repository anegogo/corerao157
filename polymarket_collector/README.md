# polymkt — Polymarket ウォレットデータ収集ツール（コピートレード向け）

Polymarket 上の **できるだけ多くのトレーダーウォレット** を発見し、コピートレードの
判断に必要なデータ（取引履歴・現在ポジション・資産評価額・オンチェーン活動・
そこから算出したパフォーマンス指標）を収集する強力なツールです。

すべて Polymarket の **公開・認証不要 API** を利用します。

---

## 特徴

- **3 系統のウォレット発見**
  1. リーダーボード（PnL / 出来高 × day/week/month/all）= 優良トレーダーの種
  2. グローバル取引フィードのページング = 稼働中の **全** ウォレットを網羅
  3. 人気マーケットのホルダー一覧 = 流動性の低い銘柄まで補完
- **ウォレットごとの詳細収集**: ポジション、資産評価額、活動履歴、全取引履歴
- **コピートレード指標の自動算出**: 実現/未実現PnL、ROI、勝率、出来高、直近性 など
- **コピー候補スコア (`copy_score`)**: 収益性・一貫性・活動量・直近性の重み付き合成
- **SQLite 保存**（依存ゼロ・重複排除・数百万行までスケール）+ CSV/JSON エクスポート
- **ライブ監視モード**（`watch`）: 取引フィードをリアルタイム追尾＝コピートレード信号源
- レート制限・並列度・リトライ（429/5xx の指数バックオフ）内蔵

---

## セットアップ

```bash
cd polymarket_collector
pip install -r requirements.txt        # 依存は httpx のみ
```

> **ネットワークの許可リスト（重要）**
> 制限付き環境では以下のホストへの外部アクセスを許可してください:
> `data-api.polymarket.com`, `gamma-api.polymarket.com`,
> `clob.polymarket.com`, `lb-api.polymarket.com`
> Claude Code on the web を使う場合は、環境の Network egress 設定に追加します。

設定は環境変数（または `.env`、`.env.example` 参照）で上書きできます。

---

## 使い方

### いちばん簡単: 全部まとめて実行
```bash
python -m polymkt collect --pages 50 --enrich-limit 2000 --out copy_targets.csv
```
リーダーボード種まき → フィード探索 → エンリッチ → 指標算出 → CSV 出力 まで一気通貫。
`copy_targets.csv` が `copy_score` 降順のコピー候補ランキングです。

### 段階的に実行
```bash
python -m polymkt seed                       # リーダーボードから種まき
python -m polymkt discover --pages 100       # 取引フィードからウォレット大量発見
python -m polymkt holders --markets 100      # 人気マーケットのホルダーも追加
python -m polymkt enrich --limit 1000        # ポジション/評価額/活動/取引を収集
python -m polymkt metrics                    # 指標とスコアを計算
python -m polymkt export --out copy_targets.csv --min-trades 5
python -m polymkt stats                      # DB統計＋トップウォレット表示
```

### 特定ウォレットだけ詳しく
```bash
python -m polymkt enrich 0xabc... 0xdef...
```

### ライブ監視（コピートレード信号）
```bash
# 追跡中ウォレット（=収集済みの全ウォレット）の新規約定だけを表示
python -m polymkt watch --interval 5 --min-usd 100
# すべての約定を表示したい場合は --all
```

---

## 出力

`copy_targets.csv` の主なカラム:

| カラム | 意味 |
|---|---|
| `copy_score` | コピー候補スコア（0–100、高いほど有望） |
| `total_pnl` / `realized_pnl` / `unrealized_pnl` | 損益 |
| `roi_pct` | 投下資金に対する利益率 |
| `win_rate` | 決済済みポジションの勝率 |
| `trade_count` / `markets_traded` / `total_volume_usd` | 活動量 |
| `days_since_last` | 最終取引からの経過日数（直近性） |
| `portfolio_value` | 現在の資産評価額 |

`copy_score` の重みは `polymkt/metrics.py` の `WEIGHTS` で自由に調整できます。

---

## データの保存先

すべて SQLite (`polymarket.db`) に保存されます。任意の SQL で分析可能:

```sql
SELECT address, copy_score, total_pnl, roi_pct, win_rate, trade_count
FROM wallet_metrics
WHERE trade_count >= 20 AND win_rate >= 0.55 AND days_since_last <= 7
ORDER BY copy_score DESC
LIMIT 50;
```

テーブル: `wallets`, `trades`, `positions`, `portfolio`, `activity`, `wallet_metrics`

---

## 注意 / 免責

- 本ツールは **公開データの収集・分析** 用です。Polymarket の利用規約・各地域の
  法規制（金融商品該当性等）を遵守してください。
- スコアやランキングは投資助言ではありません。コピートレードは自己責任で。
- API への礼節を守るため、`POLYMKT_RATE_LIMIT` を過度に上げないでください。
