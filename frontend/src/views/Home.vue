<template>
  <div class="home">
    <!-- 顶栏 -->
    <header class="topbar">
      <span class="brand">🤖 NL2SQL</span>
      <nav class="tabs">
        <span :class="{ on: tab === 'query' }" @click="tab = 'query'">对话</span>
        <span :class="{ on: tab === 'ingest' }" @click="switchIngest">建库</span>
        <span :class="{ on: tab === 'history' }" @click="switchHistory">历史</span>
        <span :class="{ on: tab === 'datasources' }" @click="switchDatasources">数据源</span>
      </nav>
      <span class="user">
        {{ username }}
        <el-tag v-if="role === 'admin'" size="small" type="warning">管理员</el-tag>
        <el-button link type="primary" @click="pwdDlg = true">改密</el-button>
        <el-button link type="primary" @click="logout">退出</el-button>
      </span>
    </header>

    <!-- ===== 对话页（ChatGPT 式） ===== -->
    <main v-if="tab === 'query'" class="chat">
      <div class="chat-stream" ref="streamEl">
        <el-empty v-if="!messages.length && !running"
                  description="用中文提问，如：查询工资大于5000的员工" />

        <div v-for="(m, mi) in messages" :key="mi" class="turn">
          <!-- 用户气泡 -->
          <div class="bubble-user">
            {{ m.question }}
            <span class="bubble-meta" v-if="m.dsName"> · {{ m.dsName }}</span>
          </div>
          <!-- AI 回复：推理折叠 + 关键产出 -->
          <div class="bubble-ai">
            <ChatMessage :events="m.events" @confirm="doConfirm" />
          </div>
        </div>

        <!-- 正在进行的一轮（占位，事件流实时填入） -->
        <div v-if="running && pending" class="turn">
          <div class="bubble-user">{{ pending.question }}</div>
          <div class="bubble-ai">
            <ChatMessage :events="pending.events" @confirm="doConfirm" />
          </div>
        </div>

        <div class="agentstate" v-if="!agentReady && agentReady !== null">
          ⚠️ Agent 未就绪：{{ agentError || '请检查 .env 配置' }}
        </div>
      </div>

      <!-- 底部输入区 -->
      <div class="composer">
        <div class="composer-bar">
          <el-select v-model="datasourceId" placeholder="默认数据源" clearable
                     style="width: 240px" size="small" @focus="loadDatasources">
            <el-option v-for="d in dsOptions" :key="d.id"
                       :label="`${d.name}（${d.host}/${d.dbname}）`" :value="d.id" />
          </el-select>
          <span class="dshint">切换后自动重读该库表结构</span>
        </div>
        <div class="composer-input">
          <el-input v-model="question" type="textarea" :rows="2"
                    placeholder="输入问题，Enter 发送 · Shift+Enter 换行"
                    @keydown.enter.exact.prevent="run" />
          <el-button type="primary" :loading="running" class="send"
                    @click="run">{{ running ? '思考中' : '发送' }}</el-button>
        </div>
      </div>
    </main>

    <!-- ===== 建库页 ===== -->
    <main v-else-if="tab === 'ingest'" class="body">
      <CreateDb @created="onDbCreated" />
    </main>

    <!-- ===== 历史页 ===== -->
    <main v-else-if="tab === 'history'" class="body">
      <div class="histbar">
        <span class="hinthist" v-if="role === 'admin'">
          管理员视图：可见全部账户（含已删除），可恢复
        </span>
        <span class="hinthist" v-else>仅显示你自己的查询历史</span>
        <el-popconfirm title="清空你的全部历史？（管理员仍可看见并恢复）"
                       @confirm="clearHistory">
          <template #reference>
            <el-button type="danger" size="small" plain>清空我的历史</el-button>
          </template>
        </el-popconfirm>
      </div>
      <el-table :data="history" v-loading="histLoading" stripe
                @row-click="openDetail" class="hist">
        <el-table-column prop="created_at" label="时间" width="170" />
        <el-table-column prop="username" label="用户" width="100"
                         v-if="role === 'admin'" />
        <el-table-column prop="question" label="问题" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.deleted" size="small" type="info">已删除</el-tag>
            <el-tag v-else size="small"
                    :type="row.status === 'success' ? 'success' : 'danger'">
              {{ row.status === 'success' ? '成功' : '失败' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="steps" label="步数" width="70" />
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">
            {{ row.elapsed_ms != null ? (row.elapsed_ms / 1000).toFixed(1) + 's' : '-' }}
          </template>
        </el-table-column>
        <el-table-column prop="row_count" label="行数" width="70" />
        <el-table-column label="操作" width="90" fixed="right">
          <template #default="{ row }">
            <el-popconfirm v-if="!row.deleted" title="删除这条历史？"
                           @confirm.stop="removeOne(row)">
              <template #reference>
                <el-button link type="danger" @click.stop>删除</el-button>
              </template>
            </el-popconfirm>
            <el-button v-else-if="role === 'admin'" link type="primary"
                       @click.stop="restoreOne(row)">恢复</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="histPage" :page-size="10"
                     :total="histTotal" layout="total, prev, pager, next"
                     class="pager" @current-change="loadHistory" />
    </main>

    <!-- ===== 数据源页 ===== -->
    <main v-else class="body">
      <Datasources @changed="loadDatasources" />
    </main>

    <!-- 历史详情：完整事件回放 -->
    <el-drawer v-model="detailOpen" size="640px" :title="detail.question">
      <div class="detail-meta">
        <el-tag v-if="detail.deleted" type="info">已删除</el-tag>
        <el-tag v-else :type="detail.status === 'success' ? 'success' : 'danger'">
          {{ detail.status === 'success' ? '成功' : '失败' }}
        </el-tag>
        <span>{{ detail.created_at }}</span>
        <span v-if="detail.username">· {{ detail.username }}</span>
        <span v-if="detail.steps">· {{ detail.steps }} 步</span>
        <span v-if="detail.elapsed_ms">· {{ (detail.elapsed_ms / 1000).toFixed(1) }}s</span>
      </div>
      <div class="stream">
        <ChatMessage :events="detail.events || []" :replay="true" />
      </div>
    </el-drawer>

    <!-- 改密码 -->
    <el-dialog v-model="pwdDlg" title="修改密码" width="400px">
      <el-form :model="pwdForm" label-width="80px">
        <el-form-item label="原密码" required>
          <el-input v-model="pwdForm.old_password" type="password"
                    show-password autocomplete="current-password" />
        </el-form-item>
        <el-form-item label="新密码" required>
          <el-input v-model="pwdForm.new_password" type="password" show-password
                    placeholder="至少6位" autocomplete="new-password" />
        </el-form-item>
        <el-form-item label="确认新密码" required>
          <el-input v-model="pwdForm.confirm" type="password" show-password
                    autocomplete="new-password" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDlg = false">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="changePwd">
          确认修改
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { nextTick, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '../api'
import ChatMessage from '../components/ChatMessage.vue'
import Datasources from '../components/Datasources.vue'
import CreateDb from '../components/CreateDb.vue'

const router = useRouter()
const username = localStorage.getItem('nl2sql_user') || 'admin'
const role = localStorage.getItem('nl2sql_role') || 'user'

const tab = ref('query')
const question = ref('')
const datasourceId = ref(null)
const dsOptions = ref([])
const running = ref(false)
const messages = ref([])          // 已完成的轮次
const pending = ref(null)         // 进行中的轮次 {question, dsName, events}
const agentReady = ref(null)
const agentError = ref('')
const streamEl = ref(null)

// ---- 查询（对话流） ----
async function run() {
  const q = question.value.trim()
  if (!q || running.value) return
  question.value = ''
  const ds = dsOptions.value.find((d) => d.id === datasourceId.value)
  pending.value = { question: q, dsName: ds ? ds.name : '', events: [] }
  running.value = true
  scrollToBottom()
  try {
    const resp = await fetch('/api/query', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${localStorage.getItem('nl2sql_token')}`,
      },
      body: JSON.stringify({ question: q, datasource_id: datasourceId.value || null }),
    })
    if (resp.status === 401) {
      localStorage.removeItem('nl2sql_token')
      router.push({ name: 'login' })
      ElMessage.error('登录已过期')
      return
    }
    if (!resp.ok) {
      ElMessage.error(`HTTP ${resp.status}: ${await resp.text()}`)
      return
    }
    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      let idx
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, idx)
        buf = buf.slice(idx + 2)
        let dataLine = ''
        for (const line of chunk.split('\n')) {
          if (line.startsWith('data: ')) dataLine = line.slice(6)
        }
        if (dataLine) {
          pending.value.events.push(JSON.parse(dataLine))
          scrollToBottom()
        }
      }
    }
    // 本轮结束 → 归档
    if (pending.value) messages.value.push(pending.value)
  } catch (e) {
    ElMessage.error('连接异常: ' + e.message)
    if (pending.value?.events?.length) messages.value.push(pending.value)
  } finally {
    pending.value = null
    running.value = false
  }
}

function scrollToBottom() {
  nextTick(() => {
    const el = streamEl.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

// ---- 确认闸门 ----
async function doConfirm(confirm_id, approve) {
  try {
    await api.post('/confirm', { confirm_id, approve })
    ElMessage.success(approve ? '已确认，继续执行' : '已取消执行')
  } catch { /* 拦截器已提示 */ }
}

// ---- 数据源选项 ----
async function loadDatasources() {
  try {
    const { data } = await api.get('/datasources')
    dsOptions.value = data.items
  } catch { /* 拦截器已提示 */ }
}

// ---- 建库 ----
function switchIngest() { tab.value = 'ingest' }
function onDbCreated(dsId) {
  datasourceId.value = dsId
  loadDatasources()
  tab.value = 'query'
  ElMessage.success('已切换到新库，直接提问吧')
}

// ---- 历史 ----
const history = ref([])
const histLoading = ref(false)
const histPage = ref(1)
const histTotal = ref(0)
const detailOpen = ref(false)
const detail = ref({})

async function loadHistory() {
  histLoading.value = true
  try {
    const { data } = await api.get('/history', {
      params: { page: histPage.value, page_size: 10 },
    })
    history.value = data.items
    histTotal.value = data.total
  } finally {
    histLoading.value = false
  }
}

function switchHistory() {
  tab.value = 'history'
  loadHistory()
}

function switchDatasources() {
  tab.value = 'datasources'
}

async function openDetail(row) {
  try {
    const { data } = await api.get(`/history/${row.id}`)
    detail.value = data
    detailOpen.value = true
  } catch { /* 拦截器已提示 */ }
}

async function removeOne(row) {
  try {
    await api.delete(`/history/${row.id}`)
    ElMessage.success('已删除（管理员仍可看见并恢复）')
    loadHistory()
  } catch { /* 拦截器已提示 */ }
}

async function clearHistory() {
  try {
    const { data } = await api.delete('/history')
    ElMessage.success(`已清空 ${data.cleared} 条（软删除，管理员可恢复）`)
    histPage.value = 1
    loadHistory()
  } catch { /* 拦截器已提示 */ }
}

async function restoreOne(row) {
  try {
    await api.post(`/history/${row.id}/restore`)
    ElMessage.success('已恢复')
    loadHistory()
  } catch { /* 拦截器已提示 */ }
}

// ---- 改密码 ----
const pwdDlg = ref(false)
const pwdSaving = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })

async function changePwd() {
  if (!pwdForm.old_password || !pwdForm.new_password) {
    return ElMessage.warning('请填写原密码和新密码')
  }
  if (pwdForm.new_password.length < 6) {
    return ElMessage.warning('新密码至少6位')
  }
  if (pwdForm.new_password !== pwdForm.confirm) {
    return ElMessage.warning('两次新密码不一致')
  }
  pwdSaving.value = true
  try {
    await api.post('/auth/password', {
      old_password: pwdForm.old_password,
      new_password: pwdForm.new_password,
    })
    ElMessage.success('密码已修改')
    pwdDlg.value = false
    pwdForm.old_password = pwdForm.new_password = pwdForm.confirm = ''
  } catch { /* 拦截器已提示 */ } finally {
    pwdSaving.value = false
  }
}

function logout() {
  localStorage.removeItem('nl2sql_token')
  localStorage.removeItem('nl2sql_user')
  localStorage.removeItem('nl2sql_role')
  router.push({ name: 'login' })
}

onMounted(async () => {
  loadDatasources()
  try {
    const { data } = await api.get('/health', { baseURL: '/' })
    agentReady.value = !!data.agent_ready
    agentError.value = data.error || ''
  } catch {
    agentReady.value = null
  }
})
</script>

<style scoped>
.home { height: 100vh; display: flex; flex-direction: column;
        background: #0b1220; }

/* ---- 顶栏 ---- */
.topbar { display: flex; align-items: center; justify-content: space-between;
          padding: 0 20px; height: 50px; background: #111827;
          border-bottom: 1px solid #1f2937; flex-shrink: 0; }
.brand { font-weight: 700; font-size: 15px; color: #e2e8f0; }
.tabs { display: flex; gap: 6px; font-size: 14px; }
.tabs span { cursor: pointer; color: #94a3b8; padding: 6px 14px;
             border-radius: 8px; }
.tabs span:hover { background: #1f2937; color: #e2e8f0; }
.tabs span.on { background: #0ea5e922; color: #38bdf8; font-weight: 600; }
.user { font-size: 13px; color: #cbd5e1; display: flex; align-items: center; gap: 8px; }

/* ---- 对话流 ---- */
.chat { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.chat-stream {
  flex: 1; overflow-y: auto; padding: 24px 0 12px;
  max-width: 860px; width: 100%; margin: 0 auto;
}
.turn { margin-bottom: 20px; display: flex; flex-direction: column; gap: 10px; }
.bubble-user {
  align-self: flex-end; max-width: 78%;
  background: #1d4ed8; color: #f1f5f9;
  padding: 10px 16px; border-radius: 16px 16px 4px 16px;
  font-size: 14px; line-height: 1.6; white-space: pre-wrap;
}
.bubble-meta { opacity: .65; font-size: 12px; }
.bubble-ai {
  align-self: flex-start; max-width: 96%;
  background: #111827; border: 1px solid #1f2937;
  padding: 12px 14px; border-radius: 16px 16px 16px 4px;
}
.agentstate { background: #7f1d1d; color: #fca5a5; padding: 8px 14px;
              border-radius: 8px; font-size: 13px; }

/* ---- 输入区 ---- */
.composer {
  flex-shrink: 0; padding: 10px 20px 16px;
  max-width: 860px; width: 100%; margin: 0 auto;
  background: #0b1220;
}
.composer-bar { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.dshint { font-size: 12px; color: #64748b; }
.composer-input { display: flex; gap: 10px; align-items: flex-end; }
.composer-input :deep(textarea) { background: #111827; }
.send { width: 88px; height: 54px; font-size: 15px; }

/* ---- 其它页 ---- */
.body { flex: 1; overflow-y: auto; padding: 18px 24px;
        max-width: 960px; width: 100%; margin: 0 auto; }
.histbar { display: flex; justify-content: space-between; align-items: center;
           margin-bottom: 10px; }
.hinthist { font-size: 12px; color: #64748b; }
.pager { margin-top: 14px; display: flex; justify-content: flex-end; }
.detail-meta { display: flex; align-items: center; gap: 10px; font-size: 13px;
               color: #94a3b8; margin-bottom: 14px; flex-wrap: wrap; }
.hist :deep(tbody tr) { cursor: pointer; }
.stream { display: flex; flex-direction: column; gap: 10px; }

/* 滚动条 */
.chat-stream::-webkit-scrollbar, .body::-webkit-scrollbar { width: 6px; }
.chat-stream::-webkit-scrollbar-thumb, .body::-webkit-scrollbar-thumb {
  background: #334155; border-radius: 3px; }
</style>
