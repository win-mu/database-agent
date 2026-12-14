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
        <EventCard v-for="(ev, i) in processEvents" :key="'p'+i"
                   :ev="ev" :replay="replay" @confirm="$emit('confirm', ...arguments)" />
      </div>
    </div>

    <!-- 关键产出：SQL / 确认 / 结果 / 完成 / 错误 —— 始终可见 -->
    <EventCard v-for="(ev, i) in keyEvents" :key="'k'+i"
               :ev="ev" :replay="replay" @confirm="$emit('confirm', ...arguments)" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import EventCard from './EventCard.vue'

const props = defineProps({
  events: { type: Array, required: true },
  replay: { type: Boolean, default: false },
})
defineEmits(['confirm'])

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
.cm { display: flex; flex-direction: column; gap: 8px; }
.cm-collapse {
  border: 1px dashed #334155; border-radius: 8px; background: #0f172a88;
  overflow: hidden;
}
.cm-collapse-head {
  display: flex; align-items: center; gap: 8px;
  padding: 7px 12px; cursor: pointer; user-select: none;
  font-size: 13px; color: #94a3b8;
}
.cm-collapse-head:hover { background: #1e293b; }
.cm-collapse-title { flex: 1; }
.cm-arrow { font-size: 10px; }
.cm-collapse-body {
  padding: 8px; display: flex; flex-direction: column; gap: 6px;
  border-top: 1px solid #1e293b;
}
</style>
