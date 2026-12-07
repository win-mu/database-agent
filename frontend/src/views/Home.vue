<template>
  <div class="home">
    <!-- 顶栏 -->
    <header class="topbar">
      <span class="brand">🤖 NL2SQL 流式查询</span>
      <nav class="tabs">
        <span :class="{ on: tab === 'query' }" @click="tab = 'query'">查询</span>
        <span :class="{ on: tab === 'history' }" @click="switchHistory">历史</span>
        <span :class="{ on: tab === 'datasources' }"
              @click="switchDatasources">数据源</span>
      </nav>
      <span class="user">
        {{ username }}
        <el-tag v-if="role === 'admin'" size="small" type="warning">管理员</el-tag>
        <el-button link type="primary" @click="pwdDlg = true">改密</el-button>
        <el-button link type="primary" @click="logout">退出</el-button>
      </span>
    </header>

    <!-- ===== 查询页 ===== -->
    <main v-if="tab === 'query'" class="body">
      <div class="dsbar">
        <span class="dslabel">数据源：</span>
        <el-select v-model="datasourceId" placeholder="默认数据源（.env 配置的库）"
                   clearable style="width: 300px" @focus="loadDatasources">
          <el-option v-for="d in dsOptions" :key="d.id"
                     :label="`${d.name}（${d.host}/${d.dbname}）`"
                     :value="d.id" />
        </el-select>
        <span class="dshint">切换后自动重新读取该库的表结构</span>
      </div>

      <div class="inputrow">
        <el-input v-model="question" type="textarea" :rows="2"
                  placeholder="输入查询，如：查询工资大于5000的员工"
                  @keydown.enter.exact.prevent="run" />
        <el-button type="primary" :loading="running" class="qbtn" @click="run">
          {{ running ? '查询中…' : '查 询' }}
        </el-button>
      </div>
      <div class="agentstate" v-if="!agentReady && agentReady !== null">
        ⚠️ Agent 未就绪：{{ agentError || '请检查 .env 配置' }}
      </div>
      <div class="stream">
        <EventCard v-for="(ev, i) in events" :key="i" :ev="ev"
                   @confirm="doConfirm" />
        <el-empty v-if="!events.length && !running"
                  description="输入问题开始查询，推理过程将实时展示" />
      </div>
    </main>

    <!-- ===== 历史页 ===== -->
    <main v-else-if="tab === 'history'" class="body">
      <div class="histbar">
        <span class="hinthist" v-if="role === 'admin'">
          管理员视图：可见全部账户（含已删除），点行回放，可恢复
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
        <span v-if="detail.row_count != null">· {{ detail.row_count }} 行</span>
      </div>
      <div class="stream">
        <EventCard v-for="(ev, i) in detail.events || []" :key="i" :ev="ev"
                   :replay="true" />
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
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '../api'
import EventCard from '../components/EventCard.vue'
import Datasources from '../components/Datasources.vue'

const router = useRouter()
const username = localStorage.getItem('nl2sql_user') || 'admin'
const role = localStorage.getItem('nl2sql_role') || 'user'

const tab = ref('query')
const question = ref('查询工资大于5000的员工')
const datasourceId = ref(null)      // null = 默认数据源(.env)
const dsOptions = ref([])
const running = ref(false)
const events = ref([])
const agentReady = ref(null)
const agentError = ref('')

// ---- 查询 ----
async function run() {
  const q = question.value.trim()
  if (!q || running.value) return
  events.value = []
  running.value = true
  try {
    const resp = await fetch('/api/query', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${localStorage.getItem('nl2sql_token')}`,
      },
      body: JSON.stringify({
        question: q,
        datasource_id: datasourceId.value || null,   // ★ 带上数据源
      }),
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
        if (dataLine) events.value.push(JSON.parse(dataLine))
      }
    }
  } catch (e) {
    ElMessage.error('连接异常: ' + e.message)
  } finally {
    running.value = false
  }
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
  loadHistory()          // 每次进入都刷新（删除/恢复后回来也是最新的）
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
.home { height: 100vh; display: flex; flex-direction: column; }
.topbar { display: flex; align-items: center; justify-content: space-between;
          padding: 0 20px; height: 52px; background: #1e293b; flex-shrink: 0; }
.brand { font-weight: 700; font-size: 16px; }
.tabs { display: flex; gap: 20px; font-size: 15px; }
.tabs span { cursor: pointer; color: #94a3b8; padding: 6px 4px; border-bottom: 2px solid transparent; }
.tabs span.on { color: #38bdf8; border-bottom-color: #38bdf8; font-weight: 600; }
.user { font-size: 13px; color: #cbd5e1; display: flex; align-items: center; gap: 8px; }
.body { flex: 1; overflow-y: auto; padding: 18px 24px; max-width: 960px; width: 100%; margin: 0 auto; }
.dsbar { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.dslabel { font-size: 13px; color: #94a3b8; }
.dshint { font-size: 12px; color: #64748b; }
.inputrow { display: flex; gap: 10px; margin-bottom: 12px; }
.qbtn { width: 100px; height: 56px; font-size: 15px; }
.agentstate { background: #7f1d1d; color: #fca5a5; padding: 8px 14px;
              border-radius: 8px; font-size: 13px; margin-bottom: 12px; }
.stream { display: flex; flex-direction: column; gap: 10px; }
.pager { margin-top: 14px; display: flex; justify-content: flex-end; }
.detail-meta { display: flex; align-items: center; gap: 10px; font-size: 13px;
               color: #94a3b8; margin-bottom: 14px; flex-wrap: wrap; }
.hist :deep(tbody tr) { cursor: pointer; }
.histbar { display: flex; justify-content: space-between; align-items: center;
           margin-bottom: 10px; }
.hinthist { font-size: 12px; color: #64748b; }
</style>
