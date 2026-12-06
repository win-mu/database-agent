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
      <div class="ev-title">🔧 调用工具 {{ ev.name }}</div>
      <div class="ev-body mono">{{ ev.input }}</div>
    </template>

    <template v-else-if="ev.type === 'observation'">
      <div class="ev-title">👀 观察 · {{ ev.name }}</div>
      <div class="ev-body obs">{{ ev.output }}</div>
    </template>

    <template v-else-if="ev.type === 'sql'">
      <div class="ev-title">🧾 生成的 SQL</div>
      <pre class="sql">{{ ev.sql }}</pre>
    </template>

    <template v-else-if="ev.type === 'sql_preview'">
      <div class="ev-title">📋 请确认执行</div>
      <div class="ev-body nl">{{ ev.nl }}</div>
      <pre class="sql">{{ ev.sql }}</pre>
      <div v-if="!replay" class="btns">
        <el-button size="small" type="primary"
                   @click="$emit('confirm', ev.confirm_id, true)">✓ 确认执行</el-button>
        <el-button size="small" type="danger" plain
                   @click="$emit('confirm', ev.confirm_id, false)">✕ 取消</el-button>
        <span class="hint">超时 {{ ev.timeout }}s 未操作自动取消</span>
      </div>
      <div v-else class="ev-body muted">（历史回放 · 无需操作）</div>
    </template>

    <template v-else-if="ev.type === 'result'">
      <div class="ev-title">
        📊 查询结果 · 共 {{ ev.row_count }} 行
        <span v-if="ev.truncated">（仅展示前50行）</span>
      </div>
      <table>
        <tr><th v-for="c in ev.columns" :key="c">{{ c }}</th></tr>
        <tr v-for="(row, i) in ev.rows" :key="i">
          <td v-for="(cell, j) in row" :key="j">{{ cell }}</td>
        </tr>
      </table>
    </template>

    <template v-else-if="ev.type === 'finish'">
      <div class="ev-title">✅ 完成 · {{ ev.steps }} 步 · {{ (ev.elapsed_ms / 1000).toFixed(1) }}s</div>
      <div class="ev-body">{{ ev.answer }}</div>
    </template>

    <template v-else-if="ev.type === 'error'">
      <div class="ev-title">❌ 错误</div>
      <div class="ev-body">{{ ev.message }}</div>
    </template>
  </div>
</template>

<script setup>
defineProps({
  ev: { type: Object, required: true },
  // 历史回放时不显示确认按钮（令牌已失效）
  replay: { type: Boolean, default: false },
})
defineEmits(['confirm'])
</script>

<style scoped>
.ev { border-radius: 8px; padding: 10px 14px; font-size: 14px; line-height: 1.6;
      border-left: 4px solid #64748b; background: #1e293b; }
.ev-title { font-weight: 600; font-size: 13px; opacity: .9; margin-bottom: 4px; }
.ev-body { white-space: pre-wrap; }
.ev-body.muted, .muted { color: #94a3b8; }
.mono { font-family: Consolas, monospace; font-size: 13px; color: #fbbf24; }
.ev-body.obs { color: #94a3b8; max-height: 140px; overflow-y: auto; font-size: 13px; }
.sql { background: #0f172a; padding: 8px 10px; border-radius: 6px;
       color: #67e8f9; overflow-x: auto; font-size: 13px; font-family: Consolas, monospace; }
table { border-collapse: collapse; margin-top: 6px; font-size: 13px; }
th, td { border: 1px solid #334155; padding: 4px 12px; text-align: left; }
th { background: #334155; }

.t-step { border-color: #64748b; }
.t-step_start { border-color: #64748b; }
.t-step .ev-title { color: #94a3b8; }
.t-thought { border-color: #8b5cf6; }
.t-tool { border-color: #f59e0b; }
.t-observation { border-color: #475569; }
.t-sql { border-color: #22d3ee; }
.t-result { border-color: #22c55e; }
.t-finish { border-color: #22c55e; background: #052e16; }
.t-error { border-color: #ef4444; background: #450a0a; }
.t-sql_preview { border-color: #f59e0b; background: #451a03; }
.nl { color: #fde68a; }
.btns { display: flex; align-items: center; gap: 8px; margin-top: 8px; }
.hint { font-size: 12px; color: #94a3b8; }
</style>
