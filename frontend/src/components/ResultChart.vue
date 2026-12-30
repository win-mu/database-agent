<template>
  <div class="rc">
    <div v-if="!rows.length" class="empty rc-empty">查询成功，但没有返回数据行</div>
    <template v-else>
      <div class="rc-tabs">
        <button v-for="t in tabs" :key="t.key" type="button"
                class="rc-tab" :class="{ on: tab === t.key }" @click="switchTab(t.key)">
          {{ t.label }}
        </button>
        <template v-if="tab !== 'table' && columns.length >= 2">
          <select v-model.number="selectedCat" class="rc-axis-sel" title="X轴/维度列" @change="render">
            <option v-for="(c, i) in columns" :key="'x' + i" :value="i">维度: {{ c }}</option>
          </select>
          <select v-model.number="selectedNum" class="rc-axis-sel" title="Y轴/数值列" @change="render">
            <option v-for="(c, i) in columns" :key="'y' + i" :value="i">指标: {{ c }}</option>
          </select>
          <button type="button" class="rc-tab" @click="downloadPng">⬇️ 图表PNG</button>
        </template>
      </div>
      <div v-show="tab === 'table'" class="rc-body tablewrap">
        <table class="tbl">
          <thead>
            <tr><th v-for="c in columns" :key="c">{{ c }}</th></tr>
          </thead>
          <tbody>
            <tr v-for="(row, i) in rows" :key="i">
              <td v-for="(cell, j) in row" :key="j" :title="String(cell ?? '')">{{ cell }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-show="tab !== 'table'" ref="chartRef" class="rc-body rc-chart" />
    </template>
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

const AXIS = '#9e8a79'
const TEXT = '#fff8ee'
const SPLIT = 'rgba(251,191,36,.08)'
const TOOLTIP_BG = '#1d1512'
const PALETTE = ['#f59e0b', '#fb923c', '#34d399', '#fde68a', '#f87171', '#d97706']
const tooltipBase = {
  backgroundColor: TOOLTIP_BG,
  borderColor: 'rgba(255,255,255,.12)',
  borderWidth: 1,
  padding: [8, 12],
  textStyle: { color: TEXT, fontSize: 12 },
  extraCssText: 'border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.45);',
}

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
const selectedCat = ref(0)
const selectedNum = ref(0)

function syncDefaultAxes() {
  selectedCat.value = catIdx.value >= 0 ? catIdx.value : 0
  selectedNum.value = numIdx.value >= 0 ? numIdx.value : (props.columns.length > 1 ? 1 : 0)
}

const defaultTab = computed(() => {
  if (props.rows.length === 0) return 'table'
  if (numIdx.value === -1) return 'table'
  return 'bar'
})

function buildOption(type) {
  const cats = selectedCat.value
  const nums = selectedNum.value
  const labels = props.rows.map((r) => String(r[cats] ?? ''))
  const values = props.rows.map((r) => Number(r[nums]) || 0)

  if (type === 'pie') {
    return {
      color: PALETTE,
      tooltip: { ...tooltipBase, trigger: 'item' },
      legend: {
        type: 'scroll', bottom: 0, textStyle: { color: AXIS, fontSize: 11 },
        pageTextStyle: { color: AXIS },
      },
      series: [{
        type: 'pie', radius: ['36%', '64%'], center: ['50%', '44%'],
        data: labels.map((name, i) => ({ name, value: values[i] })),
        label: { color: '#c8ccd8', fontSize: 11 },
        labelLine: { lineStyle: { color: 'rgba(255,255,255,.2)' } },
        itemStyle: { borderColor: '#15100e', borderWidth: 2 },
      }],
    }
  }
  const seriesData = type === 'line'
    ? {
        type: 'line', smooth: true, data: values,
        symbol: 'circle', symbolSize: 6,
        lineStyle: { color: '#fbbf24', width: 2.5 },
        itemStyle: { color: '#fbbf24', borderColor: '#15100e', borderWidth: 1 },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: 'rgba(245,158,11,.28)' },
            { offset: 1, color: 'rgba(245,158,11,.02)' },
          ]),
        },
      }
    : {
        type: 'bar', data: values, barMaxWidth: 34,
        itemStyle: {
          borderRadius: [6, 6, 0, 0],
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: '#fbbf24' },
            { offset: 1, color: '#d97706' },
          ]),
        },
      }
  return {
    tooltip: { ...tooltipBase, trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(255,255,255,.04)' } } },
    grid: { left: 8, right: 14, top: 24, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category', data: labels,
      axisLine: { lineStyle: { color: SPLIT } },
      axisTick: { show: false },
      axisLabel: { color: AXIS, fontSize: 11, rotate: labels.some((l) => l.length > 6) ? 30 : 0 },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: AXIS, fontSize: 11 },
      splitLine: { lineStyle: { color: SPLIT } },
    },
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

function downloadPng() {
  if (!chart) return
  const url = chart.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#15100e' })
  const a = document.createElement('a')
  a.href = url
  a.download = `chart_${Date.now()}.png`
  a.click()
}

function onResize() { chart?.resize() }

watch(
  () => [props.columns, props.rows],
  () => { syncDefaultAxes(); tab.value = defaultTab.value; if (chart) { chart.dispose(); chart = null } nextTick(render) },
  { deep: true },
)

onMounted(() => {
  syncDefaultAxes()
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
.rc-empty { padding: 18px 0 8px; }
.rc-tabs { display: flex; gap: 6px; margin-bottom: 10px; flex-wrap: wrap; align-items: center; }
.rc-tab {
  font-size: 12px; padding: 5px 12px; border-radius: 999px; cursor: pointer;
  background: rgba(255, 255, 255, .05); color: var(--muted);
  border: 1px solid var(--line); transition: color .15s, background .15s, border-color .15s;
}
.rc-tab:hover { color: var(--text); border-color: rgba(255, 255, 255, .22); }
.rc-tab.on { background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 600; }
.rc-axis-sel {
  font-size: 11.5px; padding: 4px 8px; border-radius: 8px;
  background: rgba(255, 255, 255, .06); color: var(--text);
  border: 1px solid var(--line); outline: none;
}

.rc-body {
  max-height: 340px; overflow: auto;
  border: 1px solid var(--line); border-radius: 12px;
  background: rgba(0, 0, 0, .16);
}
.rc-chart { height: 290px; max-height: none; border: none; background: transparent; overflow: hidden; }

table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
th, td {
  border-bottom: 1px solid var(--line); padding: 8px 10px; text-align: left;
  white-space: nowrap; max-width: 320px; overflow: hidden; text-overflow: ellipsis;
}
th {
  color: var(--muted); font-size: 11px; font-weight: 600; letter-spacing: 1px;
  text-transform: uppercase; background: rgba(255, 255, 255, .035);
  position: sticky; top: 0; z-index: 1;
}
td { color: #d5d9e4; font-family: var(--mono); font-variant-numeric: tabular-nums; }
tbody tr:last-child td { border-bottom: none; }
tbody tr:hover td { background: rgba(255, 255, 255, .03); }

@media (max-width: 880px) {
  .rc-tabs { gap: 5px; margin-bottom: 8px; }
  .rc-tab { font-size: 11.5px; padding: 5px 10px; }
  .rc-body { max-height: 260px; }
  .rc-chart { height: 220px; }
  th, td { padding: 7px 9px; max-width: 220px; font-size: 12px; }
}
</style>
