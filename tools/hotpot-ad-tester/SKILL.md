---
name: hotpot-ad-tester
description: 自动化测试微信小游戏《锅里捞啥》在鸿蒙真机（HarmonyOS NEXT / HDC）上的激励视频广告与原生模板广告，内置 8 轮实测沉淀的全部防卡死自愈机制、多轮轮间休息、定时 AI 巡检看护与统计报表生成。
---

# 锅里捞啥 — 鸿蒙真机广告自动化测试 Skill

## 适用场景
用于对微信小游戏 **《锅里捞啥》**（代码目录：`E:\codex\hotpot\hotPotGame\hotPotGame\app\HotPot`）在鸿蒙真机（HarmonyOS NEXT）上进行激励视频广告与原生模板广告的自动化功能验证、多轮压测及异常自愈巡检。

---

## 一、广告位与游戏流程清单

### 1. 原生模板广告（`wx.createCustomAd`）
- **食材图鉴 (`collection`)**：`adunit-c71919c100419c22`（入口：主界面左上角「图鉴」图标）
- **我的成就 (`achievements`)**：`adunit-ed625cbfe9bd497b`（入口：主界面「我的」→「成就」）
- **系统设置 (`settings`)**：`adunit-253cf09b57a1e3d9`（入口：主界面右上角「设置」）
- **地域榜单 (`ranking`)**：`adunit-253cf09b57a1e3d9`（入口：「设置」→「地域榜单」）

### 2. 激励视频广告（`wx.createRewardedVideoAd`）
- **第 3 关第 2 次及以后失败复活**：`adunit-406d51b037be9f14`
  - 第 1 次失败：免费复活（前 3 张移入寄存区）。
  - 第 2 次及以后失败：点击「▶ 看视频复活」：
    - 看满 30 秒关闭 → 复活成功（托盘腾出 3 格）。
    - 未满 30 秒提前点击「关闭」→「放弃」→ **不复活**，提示「看完整段视频后才能复活」。
- **烹饪模式跳过冷却**：`adunit-406d51b037be9f14`
- **烹饪模式超时续时**：`adunit-4bfa2babdf8bbd0e`

---

## 二、真机前置准备（HarmonyOS NEXT）

1. 连接鸿蒙手机（**推荐 USB 有线连接**，截图与 UI 树传输速度比无线 TCP 快 3~5 倍；无线调试也可正常兼容）。
2. 确认设备已授权并连接：
   ```powershell
   & "D:\Program Files\Huawei\DevEco Studio\sdk\default\openharmony\toolchains\hdc.exe" list targets -v
   ```
   若状态为 `Unauthorized`，请在手机屏幕勾选「始终允许这台计算机进行调试」并允许。
3. 设置屏幕 5 小时不熄屏（脚本启动及每轮开始也会自动执行）：
   ```powershell
   hdc shell "power-shell wakeup; power-shell timeout -o 18000000; power-shell setmode 602"
   ```

---

## 三、执行自动化测试脚本

脚本位于 `E:\codex\hotpot\hotPotGame\hotPotGame\tools`：
- 核心脚本：`hotpot_ad_test.py`（Python 3 + `pillow`）
- Bash 启动脚本：`run_ad_test.sh`

### 常用命令
```bash
# 跑 1 轮验收（激励视频 30s/提前关闭 + 20次主流程 + 50次图鉴/成就原生广告）
bash E:/codex/hotpot/hotPotGame/hotPotGame/tools/run_ad_test.sh --rounds 1

# 跑 50 轮全量压测（每轮结束自动随机休息 5~15 分钟）
bash E:/codex/hotpot/hotPotGame/hotPotGame/tools/run_ad_test.sh --rounds 50 --rest-min 300 --rest-max 900

# 中断/断连后断点续跑
bash E:/codex/hotpot/hotPotGame/hotPotGame/tools/run_ad_test.sh --rounds 50 --resume --rest-min 300 --rest-max 900
```

### 关键参数
- `--rounds N`：总轮数（默认 1）
- `--max-taps 60`：触发托盘满失败的最大点牌次数（默认 60）
- `--rewarded-ads-per-round 40`：每轮激励视频广告总测试次数（默认 40）
- `--revive-full-min 30 --revive-full-max 35`：每轮看满 30s 复活次数范围（默认 30~35 次，其余 5~10 次为提前关闭测试）
- `--main-flows-per-round 20`：每轮主流程次数（默认 20）
- `--native-ads-per-round 10`：每轮原生模板广告点击测试次数（默认 10，与 40 次激励合计每轮 50 次广告）
- `--dwell-min 20 --dwell-max 60`：进入广告后随机停留秒数（默认 20~60 秒）
- `--rest-min 300 --rest-max 900`：每轮结束后随机休息秒数（默认 5~15 分钟）
- `--pin 123456`：锁屏自动解锁密码
- `--resume`：从 `ad_test_results/stats.json` 断点续跑

---

## 四、实测沉淀的自愈与防阻塞机制（已内置于 `hotpot_ad_test.py`）

经过 8 轮、1,100+ 次真机事件验证与 AI 巡检迭代，脚本已内置以下关键防卡死与提速优化：
1. **合并批量点击（`click_batch`）**：棋盘多牌点击、「我的 → 成就」等连续操作合并为单次 `hdc shell` 调用，大幅减少进程开销与点击卡顿感；跳过重复 `ensure_unlocked()` 与连续主棋盘二次校验。
2. **跨日重置与通关弹窗自动推进**：检测到「第 1/2 关完成」胜利弹窗（`is_victory_dialog_open`）时自动点击「下一关」，推进至第 3 关。
3. **黑底全屏广告落地页防误判**：主界面识别额外校验右上角微信小游戏浅色胶囊，过滤红字/绿植背景的全屏广告页；关闭广告页时自动尝试左上角 `×` `(98, 224)`。
4. **不在微信 / 外部 App / 黑屏卡死自愈**：
   - 不在微信（桌面、应用市场、快手、红果短剧等）→ 自动 `aa start -b com.tencent.wechat -a EntryAbility` 拉回；
   - 检测到纯黑卡死屏（`is_black_screen`）、连续 3 次 `page_open_failed` 或连续 6 次 `ad_not_loaded` → 自动 `aa force-stop com.tencent.wechat` 重启微信自愈。
5. **无手势确定性找回「锅里捞啥」**：绕开微信下拉抽屉隐藏节点与前 8 格被广告小程序顶掉的问题，统一走 **「发现」→「小程序」→「最近使用」→（下滑翻页）→ 点击「锅里捞啥」**。
6. **HDC 断连重试**：`_run()` 遇到瞬时超时或 USB/Wi-Fi 抖动时自动重新探测目标设备并重试。

---

## 五、长跑任务 AI 定时巡检规范（如需要无人值守跑多轮）

当运行长跑任务时，可使用 `schedule` 工具配置每 30 分钟巡检（`CronExpression: "*/30 * * * *"`）：
1. 检查后台任务状态、`ad_test_results/stats.json` 与最后日志时间戳；
2. 若已达到目标轮数（`rounds_completed == rounds_target`），取消定时任务并汇总输出最终报告；
3. 若正处于正常 `round_rest`（5~15 分钟）或日志持续推进，保持运行不干预；
4. 若出现连续报错、任务异常退出或超过 18 分钟无进展，立即抓取 `ad_test_results/tmp/cur_screen.jpeg` 与 `cur_layout.json` 定位根因，优化 `hotpot_ad_test.py` 后以 `--resume` 恢复续跑。

---

## 六、输出产物
位于 `E:\codex\hotpot\hotPotGame\hotPotGame\tools\ad_test_results\`：
- `stats.json`：结构化统计数据（支持 `--resume` 断点续跑）
- `events.csv`：带时间戳的逐条操作与广告结果明细
- `report.md`：Markdown 汇总报告（总进入广告次数、复活成功/提前关闭未复活、广告无法打开次数、分轮明细）
