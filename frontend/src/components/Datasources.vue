<template>
  <div class="ds">
    <div class="panel">
      <div class="panel-h">
        <h3>🔌 数据源 <span class="badge info">{{ items.length }}</span></h3>
        <button class="btn primary sm" @click="openForm">+ 添加数据源</button>
      </div>
      <p class="hint tip">
        没有公网 MySQL？① 对话页直接可用<b>默认库</b>与<b>🌟 公共只读体验库</b>；② 点对话页<b>「🦆 传 Excel/CSV 直查」</b>秒级分析本地表格（每账号限 {{ quotaMb }}MB / 默认保存 30 天，到期可申请延期）；③ 如需连接本机 MySQL，可通过 cpolar / ngrok / frp 内网穿透后填入公网地址。
      </p>
      <div class="quota-bar">
        <span>🦆 个人上传空间：<b>{{ usedMb }} MB</b> / {{ quotaMb }} MB</span>
        <div class="quota-track"><i :style="{ width: quotaPct + '%' }"></i></div>
        <span class="muted">上传库默认保存 30 天，到期自动清理</span>
      </div>

      <div v-if="loading" class="empty">加载中…</div>
      <div v-else-if="!items.length" class="empty">还没有接入数据源，点右上角「+ 添加数据源」</div>
      <template v-else>
        <!-- 桌面端：表格 -->
        <div class="tablewrap desktop-only">
          <table class="tbl">
            <thead>
              <tr>
                <th>名称</th><th v-if="isAdmin">归属</th><th>地址 / 引擎</th><th>数据库 / 大小</th><th>有效期 / 状态</th>
                <th style="text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in items" :key="row.id">
                <td class="name">
                  {{ row.name }}
                  <span v-if="row.is_public" class="badge ok" style="margin-left:6px">公共只读</span>
                </td>
                <td v-if="isAdmin" class="mono">{{ row.is_public ? '公共' : row.owner }}</td>
                <td class="mono">{{ row.host === 'duckdb' ? 'DuckDB 文件' : `${row.host}:${row.port}` }}</td>
                <td class="mono">
                  {{ row.host === 'duckdb' ? formatSize(row.size_bytes) : row.dbname }}
                </td>
                <td>
                  <template v-if="row.host === 'duckdb'">
                    <span class="badge info">{{ row.expires_at ? `至 ${row.expires_at.slice(0, 10)}` : '长期' }}</span>
                    <span v-if="row.extend_status === 'pending'" class="badge warn" style="margin-left:6px" :title="row.extend_reason">延期审核中</span>
                    <span v-else-if="row.extend_status === 'approved'" class="badge ok" style="margin-left:6px">已延期</span>
                    <span v-else-if="row.extend_status === 'rejected'" class="badge err" style="margin-left:6px">延期已拒</span>
                    <div v-if="isAdmin && row.extend_status === 'pending' && row.extend_reason" class="testmsg" style="margin-left:0;margin-top:3px">
                      申请理由：{{ row.extend_reason }}
                    </div>
                  </template>
                  <template v-else-if="row.last_test_ok != null">
                    <span class="badge" :class="row.last_test_ok ? 'ok' : 'err'">
                      {{ row.last_test_ok ? '连通' : '失败' }}
                    </span>
                    <span class="testmsg">{{ row.last_test_msg }}</span>
                  </template>
                  <span v-else class="testmsg muted">未测试</span>
                </td>
                <td class="ops">
                  <button v-if="row.host === 'duckdb'" class="linkbtn" @click="openPreview(row)">预览数据</button>
                  <button class="linkbtn" :disabled="testingId === row.id" @click="testOne(row)">
                    {{ testingId === row.id ? '测试中…' : '测试' }}
                  </button>
                  <button v-if="row.host === 'duckdb' && !isAdmin && row.owner === currentUser && row.extend_status !== 'pending'"
                          class="linkbtn" @click="openExtendDlg(row)">申请延期</button>
                  <template v-if="isAdmin && row.host === 'duckdb' && row.extend_status === 'pending'">
                    <button class="linkbtn" style="color:#34d399" @click="reviewExtend(row, true)">同意+30天</button>
                    <button class="linkbtn danger" @click="reviewExtend(row, false)">拒绝</button>
                  </template>
                  <el-popconfirm v-if="!row.is_public || isAdmin" title="删除该数据源？" @confirm="remove(row)">
                    <template #reference>
                      <button class="linkbtn danger">删除</button>
                    </template>
                  </el-popconfirm>
                  <span v-else class="muted" style="font-size:12px">只读体验</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 移动端：卡片 -->
        <div class="dcards">
          <div v-for="row in items" :key="row.id" class="dcard">
            <div class="dcard-top">
              <span class="dcard-name">
                {{ row.name }}
                <span v-if="row.is_public" class="badge ok" style="margin-left:6px">公共只读</span>
              </span>
              <span v-if="row.last_test_ok != null" class="badge" :class="row.last_test_ok ? 'ok' : 'err'">
                {{ row.last_test_ok ? '连通' : '失败' }}
              </span>
              <span v-else class="badge muted">未测试</span>
            </div>
            <div class="dcard-meta">
              <span v-if="isAdmin" class="mono">归属: {{ row.is_public ? '公共' : row.owner }} ·</span>
              <span class="mono">{{ row.host === 'duckdb' ? `DuckDB · ${formatSize(row.size_bytes)}` : `${row.host}:${row.port}` }}</span>
              <span v-if="row.host === 'duckdb' && row.expires_at">· 至 {{ row.expires_at.slice(0, 10) }}</span>
              <span v-else>· {{ row.username }} / {{ row.dbname }}</span>
            </div>
            <div v-if="row.extend_status === 'pending'" class="dcard-msg" style="color:#fbbf24">
              ⏳ 延期审核中{{ row.extend_reason ? `（${row.extend_reason}）` : '' }}
            </div>
            <div v-if="row.last_test_msg" class="dcard-msg">{{ row.last_test_msg }}</div>
            <div class="dcard-ops">
              <button v-if="row.host === 'duckdb'" class="btn sm ghost" @click="openPreview(row)">预览数据</button>
              <button class="btn sm ghost" :disabled="testingId === row.id" @click="testOne(row)">
                {{ testingId === row.id ? '测试中…' : '测试连接' }}
              </button>
              <button v-if="row.host === 'duckdb' && !isAdmin && row.owner === currentUser && row.extend_status !== 'pending'"
                      class="btn sm" @click="openExtendDlg(row)">申请延期</button>
              <template v-if="isAdmin && row.host === 'duckdb' && row.extend_status === 'pending'">
                <button class="btn sm primary" @click="reviewExtend(row, true)">同意+30天</button>
                <button class="btn sm danger" @click="reviewExtend(row, false)">拒绝</button>
              </template>
              <el-popconfirm v-if="!row.is_public || isAdmin" title="删除该数据源？" @confirm="remove(row)">
                <template #reference>
                  <button class="btn sm danger">删除</button>
                </template>
              </el-popconfirm>
            </div>
          </div>
        </div>
      </template>
    </div>

    <el-dialog v-model="dlg" title="添加数据源（仅支持 MySQL）" width="520px">
      <div class="warnbox">
        安全提示：平台对查询强制只读校验（SELECT + LIMIT），仍建议为对方数据库创建只读账号：
        <code>CREATE USER 'nl2sql'@'%' IDENTIFIED BY 'xxx'; GRANT SELECT ON 库名.* TO 'nl2sql'@'%';</code>
      </div>
      <el-form :model="form" label-position="top" class="ds-form" @submit.prevent>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" placeholder="如：客户订单库" />
        </el-form-item>
        <el-form-item label="主机" required>
          <el-input v-model="form.host" placeholder="如 1.2.3.4 或 db.example.com" />
        </el-form-item>
        <el-form-item label="端口" required>
          <el-input-number v-model="form.port" :min="1" :max="65535" controls-position="right" style="width: 100%" />
        </el-form-item>
        <el-form-item label="用户名" required>
          <el-input v-model="form.username" autocomplete="off" />
        </el-form-item>
        <el-form-item label="密码" required>
          <el-input v-model="form.password" type="password" show-password autocomplete="new-password" />
        </el-form-item>
        <el-form-item label="数据库名" required>
          <el-input v-model="form.dbname" placeholder="如 order_db" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dlg-foot">
          <button class="btn ghost" @click="dlg = false">取消</button>
          <button class="btn primary" :disabled="saving" @click="create">
            <span v-if="saving" class="dotspin"></span>
            {{ saving ? '测试连接中…' : '测试并保存' }}
          </button>
        </div>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDlg" :title="`数据预览 · ${previewTitle}`" width="760px" align-center destroy-on-close>
      <div v-if="previewLoading" class="empty">正在读取前 5 行样本…</div>
      <div v-else-if="!previewTables.length" class="empty">暂无可预览的表数据</div>
      <div v-else style="max-height:60vh;overflow:auto;">
        <div v-for="tbl in previewTables" :key="tbl.name" style="margin-bottom:18px;">
          <div style="font-weight:600;margin-bottom:8px;color:#fde68a;">
            表 {{ tbl.name }} <span class="muted" style="font-weight:400;font-size:12px;">（共 {{ tbl.total_rows }} 行，展示前 {{ tbl.rows.length }} 行）</span>
          </div>
          <div style="overflow-x:auto;border:1px solid rgba(251,191,36,0.18);border-radius:8px;">
            <table class="dtable" style="font-size:12px;">
              <thead><tr><th v-for="c in tbl.columns" :key="c">{{ c }}</th></tr></thead>
              <tbody>
                <tr v-for="(r, idx) in tbl.rows" :key="idx">
                  <td v-for="(cell, ci) in r" :key="ci">{{ cell }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="extendDlg" title="申请延长文件库保存期（+30 天）" width="440px">
      <p class="hint" style="margin:0 0 10px">
        目标库：<b>{{ extendTarget?.name }}</b>（当前到期：{{ extendTarget?.expires_at?.slice(0, 10) || '-' }}）
      </p>
      <el-input v-model="extendReason" type="textarea" :rows="3" maxlength="120" show-word-limit
                placeholder="请简述延期使用原因（提交后需管理员审批同意）" />
      <template #footer>
        <div class="dlg-foot">
          <button class="btn ghost" @click="extendDlg = false">取消</button>
          <button class="btn primary" :disabled="extendSaving || !extendReason.trim()" @click="submitExtend">
            {{ extendSaving ? '提交中…' : '提交延期申请' }}
          </button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const emit = defineEmits(['changed'])

const loading = ref(false)
const items = ref([])
const usedBytes = ref(0)
const quotaBytes = ref(10 * 1024 * 1024)
const isAdmin = (localStorage.getItem('nl2sql_role') || '') === 'admin'
const currentUser = localStorage.getItem('nl2sql_user') || ''
const usedMb = computed(() => (usedBytes.value / 1024 / 1024).toFixed(2))
const quotaMb = computed(() => Math.round(quotaBytes.value / 1024 / 1024))
const quotaPct = computed(() => Math.min(100, Math.round((usedBytes.value / Math.max(1, quotaBytes.value)) * 100)))

const dlg = ref(false)
const saving = ref(false)
const testingId = ref(0)
const extendDlg = ref(false)
const extendTarget = ref(null)
const extendReason = ref('')
const extendSaving = ref(false)
const previewDlg = ref(false)
const previewLoading = ref(false)
const previewTitle = ref('')
const previewTables = ref([])
const form = reactive({
  name: '', host: '', port: 3306,
  username: '', password: '', dbname: '',
})

function formatSize(bytes) {
  const b = Number(bytes || 0)
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  return `${(b / 1024 / 1024).toFixed(2)} MB`
}

async function load() {
  loading.value = true
  try {
    const { data } = await api.get('/datasources')
    items.value = data.items || []
    usedBytes.value = data.used_bytes || 0
    quotaBytes.value = data.quota_bytes || (10 * 1024 * 1024)
  } finally {
    loading.value = false
  }
}

async function openPreview(row) {
  previewTitle.value = row.name
  previewTables.value = []
  previewDlg.value = true
  previewLoading.value = true
  try {
    const { data } = await api.get(`/datasources/${row.id}/preview`, { params: { limit: 5 } })
    previewTables.value = data.tables || []
  } catch { /* 拦截器已提示 */ } finally {
    previewLoading.value = false
  }
}

function openExtendDlg(row) {
  extendTarget.value = row
  extendReason.value = ''
  extendDlg.value = true
}

async function submitExtend() {
  if (!extendTarget.value || !extendReason.value.trim()) return
  extendSaving.value = true
  try {
    await api.post(`/datasources/${extendTarget.value.id}/extend-request`, {
      reason: extendReason.value.trim(),
    })
    ElMessage.success('延期申请已提交，等待管理员审批')
    extendDlg.value = false
    load()
  } finally {
    extendSaving.value = false
  }
}

async function reviewExtend(row, approve) {
  try {
    await api.post(`/datasources/${row.id}/extend-review`, { approve, days: 30 })
    ElMessage.success(approve ? '已同意延期 +30 天' : '已拒绝延期申请')
    load()
  } catch { /* 拦截器已提示 */ }
}

function openForm() {
  Object.assign(form, { name: '', host: '', port: 3306,
                        username: '', password: '', dbname: '' })
  dlg.value = true
}

async function create() {
  if (!form.name || !form.host || !form.username || !form.password || !form.dbname) {
    return ElMessage.warning('请完整填写')
  }
  saving.value = true
  try {
    const { data } = await api.post('/datasources', form)
    ElMessage.success(`连接成功（${data.tables} 张表），已保存`)
    dlg.value = false
    load()
    emit('changed')
  } catch {
    // 400 连接失败由拦截器提示，弹窗保留便于修改
  } finally {
    saving.value = false
  }
}

async function testOne(row) {
  testingId.value = row.id
  try {
    const { data } = await api.post(`/datasources/${row.id}/test`)
    if (data.ok) ElMessage.success(data.message)
    else ElMessage.error(data.message)
    load()
  } finally {
    testingId.value = 0
  }
}

async function remove(row) {
  await api.delete(`/datasources/${row.id}`)
  ElMessage.success('已删除')
  load()
  emit('changed')
}

onMounted(load)
</script>

<style scoped>
.ds { width: 100%; max-width: 1080px; margin: 0 auto; }
.tip { margin: 0 0 12px; }
.name { font-weight: 600; color: var(--text); white-space: nowrap; }
.testmsg { font-size: 11.5px; color: var(--muted); margin-left: 6px; word-break: break-word; }
.ops { text-align: right; white-space: nowrap; }
.ops .linkbtn { padding: 2px 8px; }
.muted { color: var(--muted); }

.dcards { display: none; flex-direction: column; gap: 10px; margin-top: 4px; }
.dcard {
  background: rgba(255, 255, 255, .03); border: 1px solid var(--line);
  border-radius: 14px; padding: 12px 13px;
}
.dcard-top { display: flex; align-items: center; gap: 8px; }
.dcard-name { flex: 1; font-weight: 600; font-size: 14px; word-break: break-word; }
.dcard-meta {
  display: flex; flex-wrap: wrap; gap: 4px 6px;
  font-size: 11.5px; color: var(--muted); margin-top: 6px;
}
.dcard-msg { font-size: 11.5px; color: var(--muted); margin-top: 6px; word-break: break-word; }
.dcard-ops { display: flex; gap: 8px; margin-top: 10px; }
.dcard-ops .btn { flex: 1; }

.warnbox {
  background: rgba(251, 191, 36, .08); border: 1px solid rgba(251, 191, 36, .28);
  color: #f4d58a; border-radius: 12px; padding: 10px 12px;
  font-size: 12px; line-height: 1.65; margin-bottom: 14px; word-break: break-word;
}
.warnbox code {
  display: block; margin-top: 5px; background: rgba(0, 0, 0, .35);
  padding: 5px 8px; border-radius: 7px; font-family: var(--mono);
  font-size: 11px; color: var(--warn); white-space: pre-wrap; word-break: break-all;
}
.ds-form :deep(.el-form-item) { margin-bottom: 12px; }
.ds-form :deep(.el-form-item__label) { padding-bottom: 4px !important; line-height: 1.4 !important; }
.dlg-foot { display: flex; justify-content: flex-end; gap: 10px; }
.dlg-foot .btn { min-width: 96px; }

.quota-bar {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 9px 12px; margin-bottom: 12px; border-radius: 10px;
  background: rgba(245, 158, 11, .07); border: 1px solid rgba(245, 158, 11, .2);
  font-size: 12.5px; color: var(--text-2);
}
.quota-track {
  flex: 1; min-width: 120px; max-width: 240px; height: 6px;
  background: rgba(255, 255, 255, .08); border-radius: 999px; overflow: hidden;
}
.quota-track i {
  display: block; height: 100%; background: linear-gradient(90deg, #f59e0b, #ea580c);
  border-radius: 999px; transition: width .25s ease;
}

@media (max-width: 768px) {
  .dcards { display: flex; }
}
@media (max-width: 560px) {
  .dlg-foot .btn { flex: 1; }
}
</style>
