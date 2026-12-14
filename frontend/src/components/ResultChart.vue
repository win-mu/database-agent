<template>
  <div class="rc">
    <div class="rc-tabs">
      <span v-for="t in tabs" :key="t.key"
            :class="{ on: tab === t.key }" @click="switchTab(t.key)">
        {{ t.label }}
      </span>
    </div>
    <div v-show="tab === 'table'" class="rc-body">
      <table>
        <tr><th v-for="c in columns" :key="c">{{ c }}</th></tr>
        <tr v-for="(row, i) in rows" :key="i">
          <td v-for="(cell, j) in row" :key="j">{{ cell }}</td>
        </tr>
      </table>
    </div>
    <div v-show="tab !== 'table'" ref="chartRef" class="rc-body rc-chart" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'

const props = defineProps({
  columns: { type: Array, required: true },
  rows: { type: Array, required: true },
})

const tabs = [
  { key: 'table', label: '📋 表格' },
  { key: 'bar', label: '📊 柱状图' },
  { key: 'line', label: '📈 折线图' },
  { key: 'pie', label: '🥧 饼图' },
]

const chartRef = ref(null)
let chart = null
const tab = ref('table')

// ---- 列类型推断：数值列 / 类别列 ----
const isNum = (v) => v !== null && v !== '' && !Number.isNaN(Number(v))
const colTypes = computed(() =>
  props.columns.map((_, j) => {
    const vals = props.rows.slice(0, 50).map((r) => r[j])
    const nums = vals.filter(isNum).length
    return vals.length && nums / vals.length >= 0.8 ? 'num' : 'cat'
  }),
)
const numIdx = computed(() => colTypes.value.findIndex((t) => t === 'num'))
const catIdx = computed(() => colTypes.value.findIndex((t) => t === 'cat'))

// ---- 智能默认图：有数值列+类别列→柱状；纯数值→柱状；否则只能表格 ----
const defaultTab = computed(() => {
  if (props.rows.length === 0) return 'table'
  if (numIdx.value === -1) return 'table'
  return 'bar'
})

function buildOption(type) {
  const cats = catIdx.value >= 0 ? catIdx.value : 0
  const nums = numIdx.value >= 0 ? numIdx.value : (colTypes.value.findIndex((t) => t === 'num') , 0)
  const labels = props.rows.map((r) => String(r[cats] ?? ''))
  const values = props.rows.map((r) => Number(r[nums]) || 0)

  if (type === 'pie') {
    return {
      tooltip: { trigger: 'item' },
      series: [{
        type: 'pie', radius: ['35%', '65%'],
        data: labels.map((name, i) => ({ name, value: values[i] })),
        label: { color: '#cbd5e1' },
      }],
    }
  }
  const seriesData = type === 'line'
    ? { type: 'line', smooth: true, areaStyle: { opacity: 0.15 }, data: values }
    : { type: 'bar', data: values, itemStyle: { color: '#38bdf8', borderRadius: [4, 4, 0, 0] } }
  return {
    tooltip: { trigger: 'axis' },
    grid: { left: 50, right: 20, top: 30, bottom: 50 },
    xAxis: {
      type: 'category', data: labels,
      axisLabel: { color: '#94a3b8', rotate: labels.some((l) => l.length > 6) ? 30 : 0 },
    },
    yAxis: { type: 'value', axisLabel: { color: '#94a3b8' }, splitLine: { lineStyle: { color: '#1e293b' } } },
    series: [seriesData],
  }
}

function render() {
  if (tab.value === 'table' || !chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)
  chart.setOption(buildOption(tab.value), true)
}

function switchTab(key) {
  tab.value = key
  nextTick(render)
}

function onResize() { chart?.resize() }

watch(
  () => [props.columns, props.rows],
  () => { tab.value = defaultTab.value; if (chart) { chart.dispose(); chart = null } nextTick(render) },
  { deep: true },
)

onMounted(() => {
  tab.value = defaultTab.value
  window.addEventListener('resize', onResize)
  nextTick(render)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  chart?.dispose()
})
</script>

<style scoped>
.rc { margin-top: 6px; }
.rc-tabs { display: flex; gap: 4px; margin-bottom: 6px; }
.rc-tabs span {
  font-size: 12px; padding: 3px 10px; border-radius: 999px; cursor: pointer;
  background: #1e293b; color: #94a3b8; border: 1px solid #334155;
}
.rc-tabs span.on { background: #0ea5e9; color: #fff; border-color: #0ea5e9; }
.rc-body { max-height: 320px; overflow: auto; }
.rc-chart { height: 300px; max-height: 300px; }
table { border-collapse: collapse; font-size: 13px; width: 100%; }
th, td { border: 1px solid #334155; padding: 4px 10px; text-align: left; }
th { background: #334155; position: sticky; top: 0; }
</style>
