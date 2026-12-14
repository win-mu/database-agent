<template>
  <div class="cdb">
    <h3 class="title">🗄️ 一键建库</h3>
    <p class="sub">贴一段文本（账单/笔记/清单…）→ AI 提取表结构 → 你确认 → 建库入库，直接提问</p>

    <!-- 步骤1：贴文本 -->
    <el-input v-model="content" type="textarea" :rows="8"
              :placeholder="PLACEHOLDER" class="area" />
    <div class="actions">
      <el-button type="primary" :loading="proposing"
                 :disabled="content.trim().length < 10" @click="propose">
        ① AI 提取表结构
      </el-button>
      <el-button v-if="proposal" @click="reset">重新开始</el-button>
    </div>

    <!-- 步骤2：预览提案 → 确认 -->
    <div v-if="proposal" class="preview">
      <el-alert type="success" :closable="false" class="tip"
                :title="`AI 提取了 ${proposal.tables.length} 张表，确认无误后建库`"
                description="表名/列名已做安全校验，数据以参数化方式写入，不会执行 AI 生成的原始 SQL。" />

      <el-card v-for="t in proposal.tables" :key="t.name" class="tcard" shadow="never">
        <template #header>
          <span class="tname">📋 {{ t.name }}</span>
          <span class="tmeta">{{ t.columns.length }} 列 · {{ t.rows.length }} 行</span>
        </template>
        <el-table :data="previewRows(t)" size="small" max-height="240" stripe>
          <el-table-column v-for="c in t.columns" :key="c.name"
                           :prop="c.name" :label="`${c.name}（${c.type}）`"
                           min-width="110" show-overflow-tooltip>
            <template #header>
              <el-tooltip :content="c.comment || c.name" placement="top">
                <span>{{ c.name }}<br /><small class="ctype">{{ c.type }}</small></span>
              </el-tooltip>
            </template>
          </el-table-column>
        </el-table>
      </el-card>

      <div class="actions">
        <el-button type="success" :loading="applying" @click="apply">
          ② 确认建库并启用
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const emit = defineEmits(['created'])

const PLACEHOLDER = `例如：
3月12日 支出：午饭 25 元，打车 18 元
3月13日 支出：咖啡 22 元，超市购物 156.5 元
3月14日 收入：兼职工资 800 元
……（账单/读书笔记/物品清单/旅行计划都行）`

const content = ref('')
const proposal = ref(null)
const proposing = ref(false)
const applying = ref(false)

function previewRows(t) {
  return t.rows.slice(0, 50).map((row) => {
    const obj = {}
    t.columns.forEach((c, i) => { obj[c.name] = row[i] })
    return obj
  })
}

async function propose() {
  proposing.value = true
  try {
    const { data } = await api.post('/schema/propose',
      { content: content.value }, { timeout: 120000 })
    proposal.value = data.proposal
    ElMessage.success('提取成功，检查下方表结构')
  } catch { /* 拦截器提示 */ } finally {
    proposing.value = false
  }
}

async function apply() {
  applying.value = true
  try {
    const { data } = await api.post('/schema/apply', {
      content: content.value,
      proposal: proposal.value,
    }, { timeout: 60000 })
    ElMessage.success(`建库成功：${data.tables} 张表 / ${data.rows} 行`)
    emit('created', data.datasource_id)
    reset()
  } catch { /* 拦截器提示 */ } finally {
    applying.value = false
  }
}

function reset() {
  proposal.value = null
}
</script>

<style scoped>
.cdb { max-width: 820px; }
.title { font-size: 18px; margin-bottom: 4px; color: #e2e8f0; }
.sub { font-size: 13px; color: #94a3b8; margin-bottom: 14px; }
.area { margin-bottom: 12px; }
.actions { display: flex; gap: 10px; margin: 6px 0 16px; }
.preview { display: flex; flex-direction: column; gap: 12px; }
.tip { margin-bottom: 4px; }
.tcard { background: #111827; border: 1px solid #1f2937; }
.tname { font-weight: 700; color: #38bdf8; }
.tmeta { margin-left: 10px; font-size: 12px; color: #94a3b8; }
.ctype { color: #64748b; font-weight: 400; }
</style>
