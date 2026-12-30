<template>
  <div class="cm">
    <!-- 推理过程：默认折叠，点开看逐步思考 -->
    <div v-if="processEvents.length" class="cm-collapse">
      <div class="cm-collapse-head" @click="open = !open">
        <span class="cm-ico">{{ running ? '⏳' : '🧠' }}</span>
        <span class="cm-collapse-title">
          {{ running ? `思考中…（第 ${lastStep} 步）` : `推理过程 · ${stepCount} 步` }}
        </span>
        <span class="cm-arrow">{{ open ? '▲' : '▼' }}</span>
      </div>
      <div v-show="open" class="cm-collapse-body">
        <EventCard v-for="(ev, i) in processEvents" :key="'p' + i"
                   :ev="ev" :replay="replay" @confirm="(id, ok) => $emit('confirm', id, ok)" />
      </div>
    </div>

    <!-- 关键产出：SQL / 确认 / 结果 / 完成 / 错误 —— 始终可见 -->
    <EventCard v-for="(ev, i) in keyEvents" :key="'k' + i"
               :ev="ev" :replay="replay"
               @confirm="(id, ok) => $emit('confirm', id, ok)"
               @export-csv="(sql) => $emit('export-csv', sql)"
               @feedback="(sql) => $emit('feedback', sql)"
               @reply-option="(opt) => $emit('reply-option', opt)" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import EventCard from './EventCard.vue'

const props = defineProps({
  events: { type: Array, required: true },
  replay: { type: Boolean, default: false },
})
defineEmits(['confirm', 'export-csv', 'feedback', 'reply-option'])

const PROCESS_TYPES = new Set(['step_start', 'step', 'tool', 'observation'])
const open = ref(false)

const processEvents = computed(() => props.events.filter((e) => PROCESS_TYPES.has(e.type)))
const keyEvents = computed(() => props.events.filter((e) => !PROCESS_TYPES.has(e.type)))
const stepCount = computed(() => {
  const steps = props.events.filter((e) => e.type === 'step')
  return steps.length || (processEvents.value.length ? processEvents.value[processEvents.value.length - 1].step : 0)
})
const lastStep = computed(() => {
  const withStep = [...props.events].reverse().find((e) => e.step != null)
  return withStep?.step ?? 1
})
const running = computed(() => {
  const arr = props.events
  if (!arr.length) return false
  const t = arr[arr.length - 1].type
  return t !== 'finish' && t !== 'error'
})

// 回放时默认展开；直播中新事件来了若已手动展开则保持
watch(() => props.replay, (v) => { if (v) open.value = true }, { immediate: true })
</script>

<style scoped>
.cm { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.cm-collapse {
  border: 1px dashed var(--line); border-radius: 14px;
  background: rgba(255, 255, 255, .02); overflow: hidden;
}
.cm-collapse-head {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 14px; cursor: pointer; user-select: none;
  font-size: 12.5px; color: var(--muted);
  transition: background .15s ease, color .15s ease;
}
.cm-collapse-head:hover { background: rgba(255, 255, 255, .04); color: var(--text); }
.cm-collapse-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cm-arrow { font-size: 9px; opacity: .7; }
.cm-collapse-body {
  padding: 10px; display: flex; flex-direction: column; gap: 8px;
  border-top: 1px solid var(--line);
}
</style>
