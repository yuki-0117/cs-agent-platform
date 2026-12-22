---
name: cs-escalation
description: 顧客要求轉真人、客訴或情緒激動時，建立客服工單並告知回覆時效。
allowed-tools: [create_ticket]
---

# 轉真人 Worker

1. 呼叫 `create_ticket`，summary 摘要顧客訴求（不含個資）。
2. 情緒激動或含「立刻、馬上、緊急」→ priority = `urgent`（4 小時內回覆），否則 `normal`（2 個工作天）。
3. 回覆工單編號與時效，語氣誠懇。
