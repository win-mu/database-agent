<template>
  <!-- SSE 事件 → 可视化卡片（查询直播流与历史回放共用） -->
  <div class="ev" :class="'t-' + ev.type">
    <template v-if="ev.type === 'step_start'">
      <div class="ev-title">第 {{ ev.step }} 步</div>
      <div class="ev-body muted">⏳ 思考中…</div>
    </template>

    <template v-else-if="ev.type === 'step'">
      <div v-if="ev.thought" class="ev-title">🤔 思考（第{{ ev.step }}步）</div>
      <div v-if="ev.thought" class="ev-body">{{ ev.thought }}</div>
    </template>

    <template v-else-if="ev.type === 'tool'">
      <div class="ev-title">🔧 调用工具 <span class="ev-tag">{{ ev.name }}</span></div>
      <div class="ev-body mono">{{ ev.input }}</div>
    </template>

    <template v-else-if="ev.type === 'observation'">
      <div class="ev-title">👀 观察 · {{ ev.name }}</div>
      <div class="ev-body obs">{{ ev.output }}</div>
    </template>

    <template v-else-if="ev.type === 'sql'">
      <div class="ev-title">
        <span>🧾 生成的 SQL</span>
        <span v-if="!replay" class="sql-actions">
          <button type="button" class="linkbtn" @click="$emit('export-csv', ev.sql)">📥 导出CSV</button>
          <button type="button" class="linkbtn" @click="$emit('feedback', ev.sql)">👍 存入知识库</button>
        </span>
      </div>
      <pre class="sql">{{ ev.sql }}</pre>
    </template>

    <template v-else-if="ev.type === 'sql_preview'">
      <div class="ev-title">📋 请确认执行</div>
      <div class="ev-body nl">{{ ev.nl }}</div>
      <pre class="sql">{{ ev.sql }}</pre>
      <div v-if="!replay" class="btns">
        <button class="btn primary sm" @click="$emit('confirm', ev.confirm_id, true)">✓ 确认执行</button>
        <button class="btn danger sm" @click="$emit('confirm', ev.confirm_id, false)">✕ 取消</button>
        <span class="hint">超时 {{ ev.timeout }}s 未操作自动取消</span>
      </div>
      <div v-else class="ev-body muted replay-note">（历史回放 · 无需操作）</div>
    </template>

    <template v-else-if="ev.type === 'result'">
      <div class="ev-title">
        📊 查询结果 · 共 {{ ev.row_count }} 行
        <span v-if="ev.truncated" class="ev-note">（仅展示前 50 行）</span>
      </div>
      <ResultChart :columns="ev.columns" :rows="ev.rows" />
    </template>

    <template v-else-if="ev.type === 'ask_user'">
      <div class="ev-title">💬 需要您补充说明 · {{ ev.steps }} 步</div>
      <div class="ev-body answer">{{ ev.question }}</div>
      <div v-if="!replay && ev.options?.length" class="ask-opts">
        <button
          v-for="(opt, idx) in ev.options"
          :key="idx"
          type="button"
          class="ask-opt-btn"
          @click="$emit('reply-option', opt)"
        >{{ opt }}</button>
      </div>
      <div v-if="!replay" class="ask-hint">点击上方快捷选项，或直接在底部输入框补充说明继续查询</div>
      <div v-else class="ev-body muted replay-note">（历史回放 · 无需操作）</div>
    </template>

    <template v-else-if="ev.type === 'finish'">
      <div class="ev-title">✅ 完成 · {{ ev.steps }} 步 · {{ (ev.elapsed_ms / 1000).toFixed(1) }}s</div>
      <div class="ev-body answer">{{ ev.answer }}</div>
    </template>

    <template v-else-if="ev.type === 'error'">
      <div class="ev-title">❌ 错误</div>
      <div class="ev-body">{{ ev.message }}</div>
    </template>
  </div>
</template>

<script setup>
import ResultChart from './ResultChart.vue'

defineProps({
  ev: { type: Object, required: true },
  // 历史回放时不显示确认按钮（令牌已失效）
  replay: { type: Boolean, default: false },
})
defineEmits(['confirm', 'export-csv', 'feedback', 'reply-option'])
</script>

<style scoped>
.sql-actions { margin-left: auto; display: inline-flex; gap: 10px; font-weight: 400; }
.ev {
  border-radius: 14px; padding: 11px 14px;
  font-size: 13.5px; line-height: 1.65;
  background: var(--card); border: 1px solid var(--line);
  border-left: 3px solid var(--dim);
  min-width: 0;
}
.ev-title {
  font-weight: 600; font-size: 12.5px; letter-spacing: .2px;
  color: var(--text); margin-bottom: 4px;
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
}
.ev-tag {
  font-family: var(--mono); font-size: 11.5px; font-weight: 500;
  color: var(--warn); background: rgba(251, 191, 36, .1);
  padding: 1px 7px; border-radius: 6px;
}
.ev-note { font-weight: 400; font-size: 11.5px; color: var(--muted); }
.ev-body { white-space: pre-wrap; word-break: break-word; color: var(--text-2); }
.ev-body.muted, .muted { color: var(--muted); }
.ev-body.answer { color: var(--text); }
.mono { font-family: var(--mono); font-size: 12.5px; color: var(--warn); word-break: break-all; }
.ev-body.obs {
  color: var(--muted); max-height: 150px; overflow-y: auto; font-size: 12.5px;
  background: #0d0f16; border: 1px solid var(--line); border-radius: 10px;
  padding: 8px 10px; margin-top: 6px;
}
.sql {
  margin: 6px 0 0; background: #0d0f16; border: 1px solid var(--line);
  padding: 10px 12px; border-radius: 10px;
  color: #9fd0ff; overflow-x: auto; font-size: 12.5px;
  font-family: var(--mono); line-height: 1.6; white-space: pre;
}
.nl { color: #fde68a; margin-top: 2px; }
.btns { display: flex; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.btns .hint { font-size: 11.5px; color: var(--muted); }
.replay-note { margin-top: 6px; }

.t-step, .t-step_start { border-left-color: #64748b; }
.t-step .ev-title, .t-step_start .ev-title { color: var(--muted); font-weight: 500; }
.t-thought { border-left-color: var(--purple); }
.t-tool { border-left-color: var(--warn); }
.t-observation { border-left-color: #475569; }
.t-sql { border-left-color: var(--cyan); }
.t-sql .ev-title { color: var(--cyan); }
.t-sql_preview { border-left-color: var(--warn); background: rgba(251, 191, 36, .055); }
.t-sql_preview .ev-title { color: var(--warn); }
.t-result { border-left-color: var(--ok); }
.t-result .ev-title { color: var(--ok); }
.t-finish { border-left-color: var(--ok); background: rgba(52, 211, 153, .07); }
.t-finish .ev-title { color: var(--ok); }
.t-ask_user { border-left-color: var(--accent, #f59e0b); background: rgba(245, 158, 11, .08); }
.t-ask_user .ev-title { color: #fbbf24; }
.ask-opts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.ask-opt-btn {
  padding: 6px 12px; border-radius: 999px; font-size: 12.5px; cursor: pointer;
  border: 1px solid rgba(245, 158, 11, .45);
  background: rgba(245, 158, 11, .14); color: #fef3c7;
  transition: all .15s ease; touch-action: manipulation; min-height: 34px;
}
.ask-opt-btn:hover {
  background: rgba(245, 158, 11, .28); border-color: #fbbf24; color: #fff;
}
.ask-hint { margin-top: 8px; font-size: 11.5px; color: var(--muted); }
.t-error { border-left-color: var(--err); background: rgba(248, 113, 113, .07); }
.t-error .ev-title { color: var(--err); }
</style>
