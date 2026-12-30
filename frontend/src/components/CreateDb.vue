<template>
  <div class="cdb">
    <div class="panel">
      <div class="panel-h">
        <h3>🗄️ 一键建库</h3>
        <span class="badge info">文本 → 表结构 → 建库</span>
      </div>
      <p class="sub">贴一段文本（账单 / 笔记 / 清单…）→ AI 提取表结构 → 你确认 → 建库入库，直接提问</p>

      <el-input v-model="content" type="textarea" :rows="7"
                resize="none" :placeholder="PLACEHOLDER" class="area" />
      <div class="actions">
        <button class="btn primary" :disabled="proposing || content.trim().length < 10" @click="propose">
          <span v-if="proposing" class="dotspin"></span>
          {{ proposing ? 'AI 提取中…' : '① AI 提取表结构' }}
        </button>
        <button type="button" class="btn" :disabled="csvUploading" @click="triggerCsv">
          <span v-if="csvUploading" class="dotspin"></span>
          {{ csvUploading ? 'CSV 建库中…' : '📄 上传 CSV 直接建库' }}
        </button>
        <input ref="csvFileRef" type="file" accept=".csv,text/csv" style="display:none" @change="onCsvSelected" />
        <button v-if="proposal" class="btn ghost" @click="reset">重新开始</button>
      </div>
    </div>

    <!-- 步骤2：预览提案 → 确认 -->
    <div v-if="proposal" class="preview">
      <div class="alertbar ok">
        ✅ AI 提取了 {{ proposal.tables.length }} 张表，确认无误后建库。
        表名/列名已做安全校验，数据以参数化方式写入，不会执行 AI 生成的原始 SQL。
      </div>

      <div v-for="t in proposal.tables" :key="t.name" class="panel tcard">
        <div class="panel-h">
          <h3>📋 {{ t.name }}</h3>
          <span class="badge info">{{ t.columns.length }} 列 · {{ t.rows.length }} 行</span>
        </div>
        <div class="tablewrap">
          <table class="tbl">
            <thead>
              <tr>
                <th v-for="c in t.columns" :key="c.name" :title="c.comment || c.name">
                  {{ c.name }}<small class="ctype">{{ c.type }}</small>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, ri) in previewRows(t)" :key="ri">
                <td v-for="c in t.columns" :key="c.name">{{ row[c.name] }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="actions apply-row">
        <button class="btn primary" :disabled="applying" @click="apply">
          <span v-if="applying" class="dotspin"></span>
          {{ applying ? '建库中…' : '② 确认建库并启用' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import api, { uploadCsvSchema } from '../api'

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
const csvUploading = ref(false)
const csvFileRef = ref(null)

function triggerCsv() {
  if (csvFileRef.value) {
    csvFileRef.value.value = ''
    csvFileRef.value.click()
  }
}

async function onCsvSelected(e) {
  const file = e.target?.files?.[0]
  if (!file) return
  if (file.size > 500000) {
    ElMessage.warning('CSV 文件不能超过 500KB')
    return
  }
  csvUploading.value = true
  try {
    const csvText = await file.text()
    const rawName = (file.name || 'uploaded_data').replace(/\.csv$/i, '')
    const tableName = rawName.replace(/[^a-zA-Z0-9_]/g, '_').slice(0, 40) || 'uploaded_data'
    const { data } = await uploadCsvSchema(csvText, tableName)
    ElMessage.success(`CSV 建库成功：1 张表 / ${data.rows} 行`)
    emit('created', data.datasource_id)
  } catch { /* 拦截器提示 */ } finally {
    csvUploading.value = false
  }
}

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
.cdb { width: 100%; max-width: 880px; margin: 0 auto; }
.sub { font-size: 12.5px; color: var(--muted); margin-bottom: 12px; line-height: 1.65; }
.area :deep(.el-textarea__inner) {
  background: rgba(255, 255, 255, .035);
  box-shadow: 0 0 0 1px var(--line) inset;
  border-radius: 12px;
  padding: 11px 13px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--text);
}
.area :deep(.el-textarea__inner:focus) { box-shadow: 0 0 0 1px var(--accent) inset; }
.actions { display: flex; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
.actions .btn { flex: 1 1 160px; }
.preview { display: flex; flex-direction: column; gap: 12px; margin-top: 14px; }
.preview .panel { margin: 0; }
.tcard { padding: 14px 16px; }
.tcard .panel-h { margin-bottom: 10px; }
.ctype {
  display: block; margin-top: 2px;
  font-size: 10px; font-weight: 400; letter-spacing: 0;
  text-transform: none; color: var(--dim);
}
td { white-space: nowrap; max-width: 260px; overflow: hidden; text-overflow: ellipsis; }
.apply-row { margin-top: 2px; }
.apply-row .btn { flex: 0 1 auto; min-width: 180px; }

@media (max-width: 560px) {
  .actions .btn { flex: 1 1 100%; }
  .apply-row .btn { width: 100%; }
  .area :deep(.el-textarea__inner) { font-size: 16px; }
}
</style>
