<template>
  <div class="app-shell">
    <!-- ============ 手机端专属顶部栏（≤768px 显示） ============ -->
    <header class="m-topbar">
      <a href="/portal" class="m-back-pill" aria-label="返回统一工作台">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 18l-6-6 6-6"/></svg>
        <span>工作台</span>
      </a>
      <div class="m-top-title">
        <strong>{{ meta.title }}</strong>
        <span class="m-top-status" :class="status.cls"><i></i>{{ status.text }}</span>
      </div>
      <button type="button" class="m-avatar-btn" @click="accountSheet = true" aria-label="账号与更多">
        <span>{{ initial }}</span>
      </button>
    </header>

    <!-- ============ 侧边导航（桌面端显示） ============ -->
    <aside class="sidebar">
      <div class="brand">
        <div class="logo">N</div>
        <div>
          <b>NL2SQL</b>
          <span class="dim">流式查询中台</span>
        </div>
      </div>

      <div class="nav-group">
        <div class="nav-group-label">查询台</div>
        <button class="nav-item" :class="{ active: tab === 'query' }" @click="tab = 'query'">对话查询</button>
        <button class="nav-item" :class="{ active: tab === 'history' }" @click="switchHistory">查询历史</button>
      </div>

      <div class="nav-group">
        <div class="nav-group-label">数据</div>
        <button class="nav-item" :class="{ active: tab === 'ingest' }" @click="tab = 'ingest'">一键建库</button>
        <button class="nav-item" :class="{ active: tab === 'datasources' }" @click="switchDatasources">数据源</button>
      </div>

      <div v-if="role === 'admin'" class="nav-group">
        <div class="nav-group-label">管理</div>
        <button class="nav-item" :class="{ active: tab === 'users' }" @click="tab = 'users'">账号管理</button>
      </div>

      <a href="/portal" class="portal-back" title="返回工作台">
        <span aria-hidden="true">←</span><span>返回工作台</span>
      </a>

      <div class="side-user">
        <div class="who">
          <span class="avatar">{{ initial }}</span>
          <span class="uname">{{ username }}</span>
          <span v-if="role === 'admin'" class="badge warn">管理员</span>
        </div>
        <div class="user-links">
          <button class="linkbtn" @click="pwdDlg = true">改密</button>
          <button class="linkbtn" @click="logout">退出</button>
        </div>
      </div>
    </aside>

    <!-- ============ 主区 ============ -->
    <main class="main">
      <header class="page-head">
        <div class="head-text">
          <h1>{{ meta.title }} <span class="dim">{{ meta.en }}</span></h1>
          <div class="tagline">{{ meta.tagline }}</div>
        </div>
        <div class="pill" :class="status.cls">
          <span v-if="running" class="dotspin"></span>{{ status.text }}
        </div>
      </header>

      <!-- ===== 对话页 ===== -->
      <section v-if="tab === 'query'" class="view chat-view">
        <div class="chat-stream" ref="streamEl">
          <div v-if="agentReady === false" class="alertbar err agent-warn">
            ⚠️ Agent 未就绪：{{ agentError || '请检查 .env 配置' }}
          </div>

          <div v-if="!messages.length && !running" class="chat-empty">
            <div class="ce-logo">N</div>
            <div class="ce-title">用中文提问，AI 自动写 SQL 并查库</div>
            <div class="ce-sub">{{ emptySub }}</div>
            <div class="ce-chips">
              <button v-for="q in activeExamples" :key="q" class="chip" @click="question = q">{{ q }}</button>
            </div>
          </div>

          <div v-for="(m, mi) in messages" :key="mi" class="turn">
            <div class="bubble-user">
              {{ m.question }}
              <span class="bubble-meta" v-if="m.dsName"> · {{ m.dsName }}</span>
            </div>
            <div class="bubble-ai">
              <ChatMessage :events="m.events" @confirm="doConfirm"
                           @export-csv="doExportCsv" @feedback="(sql) => doFeedback(m.question, sql)"
                           @reply-option="quickReply" />
            </div>
          </div>

          <!-- 正在进行的一轮（占位，事件流实时填入） -->
          <div v-if="running && pending" class="turn">
            <div class="bubble-user">{{ pending.question }}</div>
            <div class="bubble-ai">
              <div v-if="!pending.events.length" class="thinking"><i></i><i></i><i></i></div>
              <ChatMessage v-else :events="pending.events" @confirm="doConfirm"
                           @export-csv="doExportCsv" @feedback="(sql) => doFeedback(pending.question, sql)"
                           @reply-option="quickReply" />
            </div>
          </div>
        </div>

        <!-- 底部输入区 -->
        <div class="composer">
          <div class="composer-inner">
            <div class="composer-bar">
              <el-select v-model="datasourceId" placeholder="默认数据源" clearable
                         size="small" class="ds-select" @focus="loadDatasources">
                <el-option v-for="d in dsOptions" :key="d.id"
                           :label="d.host === 'duckdb' ? `🦆 ${d.name}（DuckDB 文件）` : (d.is_public ? `🌟 ${d.name}（公共体验库）` : `${d.name}（${d.host}/${d.dbname}）`)"
                           :value="d.id" />
              </el-select>
              <button type="button" class="btn sm" :disabled="duckUploading" @click="triggerDuckUpload">
                {{ duckUploading ? '导入中…' : '🦆 传 Excel/CSV 直查' }}
              </button>
              <input ref="duckFileInput" type="file" accept=".xlsx,.csv" style="display:none" @change="onDuckFileChange" />
              <button type="button" class="btn sm" @click="schemaOpen = true">🗂️ 表结构</button>
              <button type="button" class="btn sm" @click="semanticOpen = true">📚 语义/收藏</button>
              <button v-if="messages.length" type="button" class="btn sm" @click="resetConversation">✨ 新对话</button>
              <span class="dshint">支持 MySQL + DuckDB 混合查询 · 多轮追问</span>
            </div>
            <SchemaDrawer v-model="schemaOpen" :datasource-id="datasourceId" @insert="insertSchemaToken" />
            <SemanticDrawer v-model="semanticOpen" :datasource-id="datasourceId" @use-query="(q) => (question = q)" />
            <div class="composer-input">
              <el-input v-model="question" type="textarea" :rows="2" resize="none"
                        class="q-input" placeholder="输入问题，Enter 发送 · Shift+Enter 换行（可点右侧麦克风语音输入）"
                        @keydown.enter.exact.prevent="run" />
              <button type="button" class="voice-btn" :class="{ recording: voiceRecording }"
                      :disabled="running || voiceTranscribing"
                      :title="voiceRecording ? '点击停止语音输入' : '语音输入中文问题'"
                      @click="toggleVoiceInput">
                {{ voiceTranscribing ? '⏳' : (voiceRecording ? '⏹' : '🎙️') }}
              </button>
              <button class="send-btn" :disabled="running || !question.trim()" @click="run">
                <span v-if="running" class="dotspin"></span>{{ running ? '思考中' : '发送' }}
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- ===== 建库页 ===== -->
      <section v-else-if="tab === 'ingest'" class="view body">
        <CreateDb @created="onDbCreated" />
      </section>

      <!-- ===== 历史页 ===== -->
      <section v-else-if="tab === 'history'" class="view body">
        <div class="panel hist-panel">
          <div class="panel-h">
            <h3>🕘 查询记录 <span class="badge info">{{ histTotal }} 条</span></h3>
            <div class="hist-tools">
              <span class="hint" v-if="role === 'admin'">管理员视图：可见全部账户（含已删除），可恢复</span>
              <span class="hint" v-else>仅显示你自己的查询历史</span>
              <el-popconfirm title="清空你的全部历史？（管理员仍可看见并恢复）" @confirm="clearHistory">
                <template #reference>
                  <button class="btn sm danger">清空我的历史</button>
                </template>
              </el-popconfirm>
            </div>
          </div>

          <div v-if="histLoading" class="empty">加载中…</div>
          <div v-else-if="!history.length" class="empty">暂无查询记录，去「对话查询」问一个试试</div>
          <template v-else>
            <!-- 桌面端：表格 -->
            <div class="tablewrap desktop-only">
              <table class="tbl hist-tbl">
                <thead>
                  <tr>
                    <th>时间</th><th v-if="role === 'admin'">用户</th><th>问题</th><th>状态</th>
                    <th>步数</th><th>耗时</th><th>行数</th><th style="text-align: right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in history" :key="row.id" @click="openDetail(row)">
                    <td class="mono nowrap">{{ row.created_at }}</td>
                    <td v-if="role === 'admin'">{{ row.username }}</td>
                    <td class="qcell">{{ row.question }}</td>
                    <td>
                      <span class="badge" :class="row.deleted ? 'muted' : (row.status === 'success' ? 'ok' : 'err')">
                        {{ row.deleted ? '已删除' : (row.status === 'success' ? '成功' : '失败') }}
                      </span>
                    </td>
                    <td class="num">{{ row.steps }}</td>
                    <td class="num">{{ row.elapsed_ms != null ? (row.elapsed_ms / 1000).toFixed(1) + 's' : '-' }}</td>
                    <td class="num">{{ row.row_count }}</td>
                    <td class="ops">
                      <template v-if="!row.deleted">
                        <el-popconfirm title="删除这条历史？" @confirm.stop="removeOne(row)">
                          <template #reference>
                            <button class="linkbtn danger" @click.stop>删除</button>
                          </template>
                        </el-popconfirm>
                      </template>
                      <button v-else-if="role === 'admin'" class="linkbtn" @click.stop="restoreOne(row)">恢复</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 移动端：卡片 -->
            <div class="hcards">
              <div v-for="row in history" :key="row.id" class="hcard" @click="openDetail(row)">
                <div class="hcard-top">
                  <span class="hcard-q">{{ row.question }}</span>
                  <span class="badge" :class="row.deleted ? 'muted' : (row.status === 'success' ? 'ok' : 'err')">
                    {{ row.deleted ? '已删除' : (row.status === 'success' ? '成功' : '失败') }}
                  </span>
                </div>
                <div class="hcard-meta mono">
                  <span>{{ row.created_at }}</span>
                  <span v-if="role === 'admin'">· {{ row.username }}</span>
                  <span>· {{ row.steps }} 步</span>
                  <span v-if="row.elapsed_ms != null">· {{ (row.elapsed_ms / 1000).toFixed(1) }}s</span>
                  <span>· {{ row.row_count }} 行</span>
                </div>
                <div class="hcard-ops">
                  <template v-if="!row.deleted">
                    <el-popconfirm title="删除这条历史？" @confirm.stop="removeOne(row)">
                      <template #reference>
                        <button class="linkbtn danger" @click.stop>删除</button>
                      </template>
                    </el-popconfirm>
                  </template>
                  <button v-else-if="role === 'admin'" class="linkbtn" @click.stop="restoreOne(row)">恢复</button>
                </div>
              </div>
            </div>

            <!-- 分页 -->
            <div class="pager">
              <button class="page-btn" :disabled="histPage <= 1" @click="gotoPage(histPage - 1)">‹</button>
              <template v-for="(p, i) in pageNumbers" :key="i">
                <span v-if="p === '…'" class="page-gap">…</span>
                <button v-else class="page-btn" :class="{ active: p === histPage }" @click="gotoPage(p)">{{ p }}</button>
              </template>
              <button class="page-btn" :disabled="histPage >= totalPages" @click="gotoPage(histPage + 1)">›</button>
              <span class="hint">第 {{ histPage }} / {{ totalPages }} 页 · 共 {{ histTotal }} 条</span>
            </div>
          </template>
        </div>
      </section>

      <!-- ===== 账号管理页（仅管理员） ===== -->
      <section v-else-if="tab === 'users' && role === 'admin'" class="view body">
        <AdminUsers :current-username="username" />
      </section>

      <!-- ===== 数据源页 ===== -->
      <section v-else class="view body">
        <Datasources @changed="loadDatasources" />
      </section>
    </main>

    <!-- 历史详情：完整事件回放 -->
    <el-drawer v-model="detailOpen" :size="isMobile ? '100%' : '640px'" :title="detail.question || '历史详情'">
      <div class="detail-meta">
        <span v-if="detail.deleted" class="badge muted">已删除</span>
        <span v-else class="badge" :class="detail.status === 'success' ? 'ok' : 'err'">
          {{ detail.status === 'success' ? '成功' : '失败' }}
        </span>
        <span class="mono">{{ detail.created_at }}</span>
        <span v-if="detail.username">· {{ detail.username }}</span>
        <span v-if="detail.steps">· {{ detail.steps }} 步</span>
        <span v-if="detail.elapsed_ms">· {{ (detail.elapsed_ms / 1000).toFixed(1) }}s</span>
      </div>
      <div class="stream">
        <ChatMessage :events="detail.events || []" :replay="true" />
      </div>
    </el-drawer>

    <!-- 改密码 -->
    <el-dialog v-model="pwdDlg" title="修改密码" :width="isMobile ? '92%' : '400px'">
      <el-form :model="pwdForm" label-position="top" class="pwd-form">
        <el-form-item label="原密码" required>
          <el-input v-model="pwdForm.old_password" type="password"
                    show-password autocomplete="current-password" />
        </el-form-item>
        <el-form-item label="新密码" required>
          <el-input v-model="pwdForm.new_password" type="password" show-password
                    placeholder="至少 6 位" autocomplete="new-password" />
        </el-form-item>
        <el-form-item label="确认新密码" required>
          <el-input v-model="pwdForm.confirm" type="password" show-password
                    autocomplete="new-password" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dlg-foot">
          <button class="btn ghost" @click="pwdDlg = false">取消</button>
          <button class="btn primary" :disabled="pwdSaving" @click="changePwd">
            <span v-if="pwdSaving" class="dotspin"></span>确认修改
          </button>
        </div>
      </template>
    </el-dialog>

    <!-- ============ 手机端底部 App TabBar ============ -->
    <nav class="m-tabbar" aria-label="手机端功能导航">
      <button type="button" class="m-tab" :class="{ active: tab === 'query' }" @click="tab = 'query'">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        <span>对话</span>
      </button>
      <button type="button" class="m-tab" :class="{ active: tab === 'history' }" @click="switchHistory">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
        <span>历史</span>
      </button>
      <button type="button" class="m-tab" :class="{ active: tab === 'ingest' }" @click="tab = 'ingest'">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/><rect x="3" y="3" width="18" height="18" rx="4"/></svg>
        <span>建库</span>
      </button>
      <button type="button" class="m-tab" :class="{ active: tab === 'datasources' }" @click="switchDatasources">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/><path d="M4 11.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/></svg>
        <span>数据源</span>
      </button>
    </nav>

    <!-- ============ 手机端账号与更多 Bottom Sheet ============ -->
    <div v-if="accountSheet" class="m-sheet-mask" @click.self="accountSheet = false">
      <div class="m-sheet" role="dialog" aria-modal="true" aria-label="账号菜单">
        <div class="m-sheet-handle"></div>
        <div class="m-sheet-user">
          <span class="m-sheet-avatar">{{ initial }}</span>
          <div class="m-sheet-meta">
            <strong>{{ username }}</strong>
            <span>{{ role === 'admin' ? '管理员账号' : '普通用户' }} · NL2SQL 中台</span>
          </div>
        </div>
        <div class="m-sheet-list">
          <button v-if="role === 'admin'" type="button" class="m-sheet-item" @click="tab = 'users'; accountSheet = false">
            <span>👥 账号管理（管理员）</span><span class="m-sheet-arrow">›</span>
          </button>
          <button type="button" class="m-sheet-item" @click="accountSheet = false; pwdDlg = true">
            <span>🔐 修改登录密码</span><span class="m-sheet-arrow">›</span>
          </button>
          <a href="/portal" class="m-sheet-item">
            <span>🏠 返回统一工作台</span><span class="m-sheet-arrow">›</span>
          </a>
          <button type="button" class="m-sheet-item danger" @click="accountSheet = false; logout()">
            <span>🚪 退出登录</span><span class="m-sheet-arrow">›</span>
          </button>
        </div>
        <button type="button" class="m-sheet-cancel" @click="accountSheet = false">取消</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from '../api'
import { goPortalLogin } from '../router'
import ChatMessage from '../components/ChatMessage.vue'
import Datasources from '../components/Datasources.vue'
import CreateDb from '../components/CreateDb.vue'
import AdminUsers from '../components/AdminUsers.vue'
import SchemaDrawer from '../components/SchemaDrawer.vue'
import SemanticDrawer from '../components/SemanticDrawer.vue'
import { exportQueryCsv, submitQueryFeedback, uploadDuckdbFile, transcribeAudio } from '../api'

const router = useRouter()
const username = localStorage.getItem('nl2sql_user') || 'admin'
const role = localStorage.getItem('nl2sql_role') || 'user'
const initial = (username || 'U').slice(0, 1).toUpperCase()

const tab = ref('query')
const accountSheet = ref(false)
const schemaOpen = ref(false)
const semanticOpen = ref(false)
const duckFileInput = ref(null)
const duckUploading = ref(false)
const voiceRecording = ref(false)
const voiceTranscribing = ref(false)
let speechRec = null
let mediaRecorder = null
let mediaChunks = []
const conversationId = ref('c_' + Math.random().toString(36).slice(2, 12))
const isMobile = ref(typeof window !== 'undefined' ? window.innerWidth <= 768 : false)
function syncMobileState() {
  isMobile.value = window.innerWidth <= 768
}
onMounted(() => window.addEventListener('resize', syncMobileState))
onUnmounted(() => window.removeEventListener('resize', syncMobileState))
const question = ref('')
const DS_STORAGE_KEY = 'nl2sql_last_ds_id'
const datasourceId = ref(null)
watch(datasourceId, (val) => {
  if (val == null || val === '') localStorage.removeItem(DS_STORAGE_KEY)
  else localStorage.setItem(DS_STORAGE_KEY, String(val))
})
const dsOptions = ref([])
const running = ref(false)
const messages = ref([])          // 已完成的轮次
const pending = ref(null)         // 进行中的轮次 {question, dsName, events}
const agentReady = ref(null)
const agentError = ref('')
const streamEl = ref(null)

// ---- 页面标题 / 状态药丸 / 示例问题 ----
const TAB_META = {
  query: { title: '对话查询', en: 'Query', tagline: '中文提问 → AI 自动写 SQL 并查库，推理过程实时可见' },
  ingest: { title: '一键建库', en: 'Ingest', tagline: '文本 → 提取表结构 → 确认建库，建好直接提问' },
  history: { title: '查询历史', en: 'History', tagline: '每一次提问与结果都可回看，管理员还能恢复已删除记录' },
  datasources: { title: '数据源', en: 'Datasources', tagline: '接入自己的 MySQL 库，密码加密存储、永不回显' },
  users: { title: '账号管理', en: 'Users', tagline: '管理系统用户、角色权限、启停状态与密码重置' },
}
const meta = computed(() => TAB_META[tab.value] || TAB_META.query)
const status = computed(() => {
  if (running.value) return { text: '查询中…', cls: 'running' }
  if (agentReady.value === false) return { text: 'Agent 未就绪', cls: 'err' }
  if (agentReady.value === null) return { text: '检查中…', cls: '' }
  return { text: '服务正常', cls: 'ok' }
})
const currentDs = computed(() => dsOptions.value.find((d) => d.id === datasourceId.value) || null)
const emptySub = computed(() => {
  const ds = currentDs.value
  if (!ds) return '当前：默认企业示例库（员工/部门/项目）· 推理过程实时可见'
  if (ds.host === 'duckdb') return `当前：🦆 ${ds.name}（DuckDB 嵌入式文件）· 点下方「表结构」可看全部字段`
  if (ds.dbname === 'life_db') return '当前：🌟 生活数据测试库（账单/打卡/学习/求职/健康/书影音 6 表 + 2 视图）'
  return `当前数据源：${ds.name}（${ds.dbname}）· 支持多轮追问与自动回问澄清`
})
const activeExamples = computed(() => {
  const ds = currentDs.value
  if (ds?.dbname === 'life_db') {
    return [
      '统计去年各月总支出与净储蓄',
      '按分类汇总今年餐饮和交通花销',
      '统计各学习方向的累计投入时长',
      '查看求职投递的面试进度分布',
      '按媒介类型统计看过的书影音数量',
    ]
  }
  if (ds?.host === 'duckdb') {
    return [
      '先帮我概览一下当前文件里有哪些表和字段',
      '统计主要分类字段的记录数量分布',
      '找出数值最大的前 10 条记录',
    ]
  }
  return [
    '查询工资大于 5000 的员工',
    '统计各部门的平均薪资',
    '找出正在进行中的项目及预算',
    '查询研发或 IT 部门薪资前 3 的员工',
  ]
})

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
      body: JSON.stringify({ question: q, datasource_id: datasourceId.value || null, conversation_id: conversationId.value }),
    })
    if (resp.status === 401) {
      localStorage.removeItem('nl2sql_token')
      localStorage.removeItem('nl2sql_user')
      localStorage.removeItem('nl2sql_role')
      if (import.meta.env.DEV) router.push({ name: 'login' })
      else goPortalLogin()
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

// ---- 确认闸门 / 导出 / 反馈 / 多轮重置 ----
async function doConfirm(confirm_id, approve) {
  try {
    await api.post('/confirm', { confirm_id, approve })
    ElMessage.success(approve ? '已确认，继续执行' : '已取消执行')
  } catch { /* 拦截器已提示 */ }
}

function resetConversation() {
  messages.value = []
  conversationId.value = 'c_' + Math.random().toString(36).slice(2, 12)
  ElMessage.success('已开启新对话上下文')
}

function insertSchemaToken(token) {
  question.value = question.value ? `${question.value} ${token}` : token
  schemaOpen.value = false
}

async function doExportCsv(sql) {
  try {
    const { data } = await exportQueryCsv(sql, datasourceId.value || null)
    const url = URL.createObjectURL(new Blob([data], { type: 'text/csv;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `query_export_${Date.now()}.csv`
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('CSV 已导出')
  } catch { /* 拦截器已提示 */ }
}

async function doFeedback(q, sql) {
  try {
    await submitQueryFeedback(q, sql, datasourceId.value || null)
    ElMessage.success('已沉淀到当前数据源 Few-shot 知识库')
  } catch { /* 拦截器已提示 */ }
}

function quickReply(opt) {
  if (running.value || !opt) return
  question.value = opt
  run()
}

// ---- 嵌入式 DuckDB：上传 Excel/CSV 零建库即传即查 ----
function triggerDuckUpload() {
  if (duckUploading.value) return
  duckFileInput.value?.click()
}

async function onDuckFileChange(e) {
  const file = e.target?.files?.[0]
  if (e.target) e.target.value = ''
  if (!file) return
  duckUploading.value = true
  try {
    const { data } = await uploadDuckdbFile(file)
    await loadDatasources()
    if (data?.datasource_id) {
      datasourceId.value = data.datasource_id
    }
    ElMessage.success(data?.message || 'DuckDB 文件导入成功，可直接提问')
  } catch { /* 拦截器已提示 */ } finally {
    duckUploading.value = false
  }
}

// ---- 语音输入：优先浏览器原生 Web Speech API，其次后端 /api/asr ----
function stopVoiceSession() {
  if (speechRec) {
    try { speechRec.stop() } catch { /* ignore */ }
    speechRec = null
  }
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    try { mediaRecorder.stop() } catch { /* ignore */ }
  }
  voiceRecording.value = false
}

async function toggleVoiceInput() {
  if (voiceRecording.value) {
    stopVoiceSession()
    return
  }
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition
  if (SpeechRec) {
    try {
      const rec = new SpeechRec()
      rec.lang = 'zh-CN'
      rec.interimResults = true
      rec.continuous = false
      const baseText = question.value ? question.value + ' ' : ''
      rec.onstart = () => { voiceRecording.value = true }
      rec.onresult = (ev) => {
        let txt = ''
        for (let i = 0; i < ev.results.length; i++) {
          txt += ev.results[i][0]?.transcript || ''
        }
        if (txt.trim()) question.value = (baseText + txt).trim()
      }
      rec.onerror = (ev) => {
        voiceRecording.value = false
        speechRec = null
        if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
          ElMessage.warning('未获得麦克风权限（HTTPS 域名启用后可完整使用浏览器语音）')
        } else if (ev.error !== 'no-speech' && ev.error !== 'aborted') {
          ElMessage.warning(`语音识别中断：${ev.error}`)
        }
      }
      rec.onend = () => {
        voiceRecording.value = false
        speechRec = null
      }
      speechRec = rec
      rec.start()
      return
    } catch {
      speechRec = null
    }
  }

  // 降级通道：MediaRecorder 录音上传 /api/asr
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    ElMessage.warning('当前浏览器或 HTTP 环境暂不支持麦克风，待 HTTPS 域名启用后即可使用语音输入')
    return
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    mediaChunks = []
    mediaRecorder = new MediaRecorder(stream)
    mediaRecorder.ondataavailable = (ev) => { if (ev.data?.size) mediaChunks.push(ev.data) }
    mediaRecorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop())
      voiceRecording.value = false
      const blob = new Blob(mediaChunks, { type: mediaRecorder?.mimeType || 'audio/webm' })
      mediaRecorder = null
      if (!blob.size) return
      voiceTranscribing.value = true
      try {
        const { data } = await transcribeAudio(blob)
        if (data?.text) {
          question.value = question.value ? `${question.value} ${data.text}` : data.text
          ElMessage.success('语音识别完成')
        }
      } catch { /* 拦截器已提示 */ } finally {
        voiceTranscribing.value = false
      }
    }
    mediaRecorder.start()
    voiceRecording.value = true
    ElMessage.info('正在录音，说完再次点击麦克风结束')
  } catch {
    ElMessage.warning('无法启动麦克风，请检查权限或在 HTTPS 环境下使用')
  }
}

onUnmounted(() => stopVoiceSession())

// ---- 数据源选项 ----
async function loadDatasources() {
  try {
    const { data } = await api.get('/datasources')
    dsOptions.value = data.items || []
    if (datasourceId.value == null) {
      const saved = localStorage.getItem(DS_STORAGE_KEY)
      if (saved) {
        const hit = dsOptions.value.find((d) => String(d.id) === saved)
        if (hit) datasourceId.value = hit.id
      }
    }
  } catch { /* 拦截器已提示 */ }
}

// ---- 建库 ----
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

const totalPages = computed(() => Math.max(1, Math.ceil(histTotal.value / 10)))
const pageNumbers = computed(() => {
  const total = totalPages.value
  const cur = histPage.value
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const list = [1]
  if (cur > 4) list.push('…')
  for (let i = Math.max(2, cur - 1); i <= Math.min(total - 1, cur + 1); i++) list.push(i)
  if (cur < total - 3) list.push('…')
  list.push(total)
  return list
})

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

function gotoPage(p) {
  if (p < 1 || p > totalPages.value || p === histPage.value) return
  histPage.value = p
  loadHistory()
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
    if (history.value.length <= 1 && histPage.value > 1) histPage.value -= 1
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
  if (import.meta.env.DEV) router.push({ name: 'login' })
  else goPortalLogin()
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
/* ============ 外壳布局 ============ */
.app-shell {
  display: flex; gap: 16px; align-items: stretch;
  width: 100%; max-width: 1480px; margin: 0 auto;
  padding: 16px; height: 100dvh; overflow: hidden;
}

/* ============ 侧边导航 ============ */
.sidebar {
  width: 208px; flex: none; max-height: 100%;
  background: var(--card); border: 1px solid var(--line); border-radius: 16px;
  padding: 14px 10px; display: flex; flex-direction: column;
  overflow-y: auto; overflow-x: hidden;
}
.brand { display: flex; align-items: center; gap: 10px; padding: 6px 10px 16px; }
.brand .logo {
  width: 30px; height: 30px; border-radius: 9px; flex: none;
  background: linear-gradient(135deg, var(--accent), var(--accent-deep));
  display: flex; align-items: center; justify-content: center;
  font-size: 15px; font-weight: 800; color: #fffbeb;
  box-shadow: 0 6px 16px rgba(245, 158, 11, .3);
}
.brand b { display: block; letter-spacing: 2px; font-size: 14.5px; font-weight: 700; line-height: 1.3; }
.brand .dim { color: var(--muted); font-size: 10.5px; display: block; line-height: 1.4; letter-spacing: 2px; }

.nav-group { margin-bottom: 14px; }
.nav-group-label {
  font-size: 10px; letter-spacing: 3px; color: var(--dim); padding: 8px 13px 6px;
  text-transform: uppercase; font-weight: 600;
}
.nav-item {
  position: relative; display: block; width: 100%;
  padding: 10px 14px; margin: 2px 0; border-radius: 10px; border: 1px solid transparent;
  background: transparent; color: var(--muted); cursor: pointer; text-align: left;
  font-size: 13.5px; letter-spacing: 1.5px; font-weight: 500;
  transition: color .15s ease, background .15s ease;
}
.nav-item:hover { background: rgba(255, 255, 255, .05); color: var(--text); }
.nav-item.active {
  color: #fef3c7; font-weight: 600; letter-spacing: 2px;
  background: linear-gradient(90deg, rgba(245, 158, 11, .22), rgba(245, 158, 11, .05));
}
.nav-item.active::before {
  content: ""; position: absolute; left: 0; top: 22%; bottom: 22%; width: 3px;
  border-radius: 3px; background: var(--accent);
}

.portal-back {
  margin-top: auto; display: inline-flex; align-items: center; gap: 6px;
  width: 100%; padding: 8px 14px; border-radius: 10px;
  color: var(--muted); font-size: 12.5px; font-weight: 500; letter-spacing: .5px;
  text-decoration: none; transition: color .15s ease, background .15s ease;
}
.portal-back:hover { background: rgba(255, 255, 255, .05); color: var(--text); }

.side-user {
  margin-top: 8px; padding: 12px 6px 2px; border-top: 1px solid var(--line);
  display: flex; flex-direction: column; gap: 8px;
}
.who { display: flex; align-items: center; gap: 8px; font-size: 13px; min-width: 0; }
.avatar {
  width: 26px; height: 26px; border-radius: 8px; flex: none;
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-weight: 700; font-size: 12px;
}
.uname { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-links { display: flex; gap: 2px; }

/* ============ 主区 ============ */
.main { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; }
.page-head {
  display: flex; align-items: flex-start; justify-content: space-between;
  gap: 14px; margin-bottom: 12px; flex-wrap: wrap; flex: none;
}
.head-text { min-width: 0; }
.page-head h1 { font-size: 22px; font-weight: 700; letter-spacing: .5px; line-height: 1.3; }
.page-head h1 .dim { color: var(--muted); font-weight: 400; font-size: 15px; margin-left: 4px; letter-spacing: 0; }
.tagline { color: var(--muted); font-size: 12px; margin-top: 3px; }

.view { flex: 1; min-height: 0; animation: viewIn .18s ease; }
@keyframes viewIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
.view.body { overflow-y: auto; overflow-x: hidden; padding-right: 2px; padding-bottom: 4px; }

/* ============ 对话页 ============ */
.chat-view { display: flex; flex-direction: column; width: 100%; max-width: 920px; margin: 0 auto; }
.chat-stream { flex: 1; overflow-y: auto; overflow-x: hidden; padding: 4px 2px 14px; }
.agent-warn { margin-bottom: 12px; }

.chat-empty { max-width: 540px; margin: 8vh auto 0; text-align: center; padding: 0 8px; }
.ce-logo {
  width: 52px; height: 52px; border-radius: 16px; margin: 0 auto 14px;
  background: linear-gradient(135deg, var(--accent), var(--accent-deep));
  display: flex; align-items: center; justify-content: center;
  font-weight: 800; font-size: 22px; color: #fffbeb;
  box-shadow: 0 10px 30px rgba(245, 158, 11, .28);
}
.ce-title { font-size: 18px; font-weight: 700; }
.ce-sub { font-size: 12.5px; color: var(--muted); margin-top: 6px; }
.ce-chips { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; margin-top: 18px; }
.chip {
  padding: 8px 13px; border-radius: 999px; border: 1px solid var(--line);
  background: rgba(255, 255, 255, .03); color: var(--muted); font-size: 12.5px;
  cursor: pointer; transition: color .15s, border-color .15s, background .15s;
}
.chip:hover { color: var(--text); border-color: rgba(255, 255, 255, .24); background: rgba(255, 255, 255, .06); }

.turn { margin-bottom: 18px; display: flex; flex-direction: column; gap: 8px; }
.bubble-user {
  align-self: flex-end; max-width: 80%;
  background: linear-gradient(135deg, rgba(245, 158, 11, .94), rgba(217, 119, 6, .92));
  color: #fffbeb; padding: 10px 15px;
  border-radius: 14px 14px 4px 14px;
  font-size: 14px; line-height: 1.6; white-space: pre-wrap; word-break: break-word;
  box-shadow: 0 4px 16px rgba(217, 119, 6, .24);
}
.bubble-meta { opacity: .7; font-size: 11.5px; }
.bubble-ai { align-self: stretch; max-width: 100%; min-width: 0; }

.thinking { display: flex; gap: 5px; padding: 13px 14px; }
.thinking i {
  width: 7px; height: 7px; border-radius: 50%; background: var(--muted);
  animation: tBounce 1.2s infinite ease-in-out;
}
.thinking i:nth-child(2) { animation-delay: .15s; }
.thinking i:nth-child(3) { animation-delay: .3s; }
@keyframes tBounce {
  0%, 60%, 100% { transform: translateY(0); opacity: .4; }
  30% { transform: translateY(-4px); opacity: 1; }
}

/* ---- 底部输入区 ---- */
.composer { flex: none; padding-top: 10px; }
.composer-inner {
  background: rgba(21, 24, 35, .92);
  border: 1px solid var(--line); border-radius: 16px;
  padding: 10px 12px 12px;
  box-shadow: 0 -8px 30px rgba(0, 0, 0, .22);
  backdrop-filter: blur(6px);
}
.composer-bar { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.ds-select { width: 240px; max-width: 68vw; }
.ds-select :deep(.el-select__wrapper) { min-height: 28px; border-radius: 9px !important; }
.dshint { font-size: 11.5px; color: var(--dim); }
.composer-input { display: flex; gap: 10px; align-items: flex-end; }
.q-input { flex: 1; min-width: 0; }
.q-input :deep(.el-textarea__inner) {
  background: rgba(255, 255, 255, .04);
  border-radius: 12px;
  padding: 10px 12px;
  font-size: 14px; line-height: 1.55;
  color: var(--text);
  box-shadow: 0 0 0 1px var(--line) inset;
}
.q-input :deep(.el-textarea__inner:focus) { box-shadow: 0 0 0 1px var(--accent) inset; }
.voice-btn {
  flex: none; height: 46px; width: 46px;
  border-radius: 12px; border: 1px solid var(--line);
  background: rgba(255, 255, 255, .04); color: var(--text);
  font-size: 18px; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
  transition: all .15s ease; touch-action: manipulation;
}
.voice-btn:hover:not(:disabled) {
  border-color: var(--accent); background: rgba(245, 158, 11, .14);
}
.voice-btn.recording {
  border-color: #f87171; background: rgba(248, 113, 113, .22); color: #fecaca;
  animation: vpulse 1.2s ease-in-out infinite;
}
.voice-btn:disabled { opacity: .45; cursor: not-allowed; }
@keyframes vpulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(248, 113, 113, .45); }
  50% { box-shadow: 0 0 0 6px rgba(248, 113, 113, 0); }
}

.send-btn {
  flex: none; height: 46px; min-width: 84px; padding: 0 18px;
  border-radius: 12px; border: 1px solid var(--accent);
  background: var(--accent); color: #fff;
  font-size: 14px; font-weight: 700; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  transition: background .15s, border-color .15s, transform .06s;
}
.send-btn:hover:not(:disabled) { background: var(--accent-2); border-color: var(--accent-2); }
.send-btn:active:not(:disabled) { transform: scale(.97); }
.send-btn:disabled { opacity: .45; cursor: not-allowed; }

/* ============ 历史页 ============ */
.hist-panel { width: 100%; max-width: 1080px; margin: 0 auto; }
.hist-tools { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }
.hist-tools .hint { margin: 0; }
.hist-tbl tbody tr { cursor: pointer; }
.qcell { min-width: 220px; max-width: 420px; color: var(--text); }
.nowrap { white-space: nowrap; }
.ops { text-align: right; white-space: nowrap; }
.ops .linkbtn { padding: 2px 8px; }

.hcards { display: none; flex-direction: column; gap: 10px; }
.hcard {
  background: rgba(255, 255, 255, .03); border: 1px solid var(--line);
  border-radius: 14px; padding: 12px 13px; cursor: pointer;
  transition: background .15s ease, border-color .15s ease;
}
.hcard:hover { background: rgba(255, 255, 255, .05); border-color: var(--line-strong); }
.hcard-top { display: flex; align-items: flex-start; gap: 10px; justify-content: space-between; }
.hcard-q { font-size: 14px; line-height: 1.55; font-weight: 500; word-break: break-word; }
.hcard-meta {
  display: flex; flex-wrap: wrap; gap: 3px 6px;
  font-size: 11px; color: var(--muted); margin-top: 8px;
}
.hcard-ops { display: flex; justify-content: flex-end; margin-top: 4px; }

/* ============ 详情抽屉 / 弹窗 ============ */
.detail-meta {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-size: 12px; color: var(--muted); margin-bottom: 14px;
}
.stream { display: flex; flex-direction: column; gap: 8px; padding-bottom: 8px; }
.pwd-form :deep(.el-form-item) { margin-bottom: 12px; }
.pwd-form :deep(.el-form-item__label) { padding-bottom: 4px !important; line-height: 1.4 !important; }
.dlg-foot { display: flex; justify-content: flex-end; gap: 10px; }
.dlg-foot .btn { min-width: 96px; }

/* ============ 移动端专属 App 视图（≤768px） ============ */
.m-topbar, .m-tabbar { display: none; }

@media (max-width: 768px) {
  .app-shell {
    flex-direction: column; gap: 0;
    height: 100dvh; min-height: 100dvh;
    padding: 0;
  }
  .sidebar, .page-head { display: none !important; }

  .m-topbar {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    flex: none; height: 54px; padding: 0 12px;
    background: rgba(14, 10, 9, 0.92);
    backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
    border-bottom: 1px solid rgba(251, 191, 36, 0.14);
    z-index: 30;
  }
  .m-back-pill {
    display: inline-flex; align-items: center; gap: 4px;
    height: 36px; padding: 0 10px; border-radius: 999px;
    background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(251, 191, 36, 0.16);
    color: var(--text); font-size: 12.5px; font-weight: 500; text-decoration: none;
    touch-action: manipulation; flex-shrink: 0;
  }
  .m-top-title {
    min-width: 0; flex: 1; text-align: center;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
  }
  .m-top-title strong { font-size: 15px; font-weight: 700; line-height: 1.2; }
  .m-top-status {
    display: inline-flex; align-items: center; gap: 4px;
    font-size: 10.5px; color: var(--muted); margin-top: 1px;
  }
  .m-top-status i { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); }
  .m-top-status.ok i { background: #34d399; }
  .m-top-status.running i { background: #f59e0b; }
  .m-top-status.err i { background: #fb7185; }

  .m-avatar-btn {
    width: 36px; height: 36px; border-radius: 50%; flex-shrink: 0;
    border: 1.5px solid rgba(251, 191, 36, 0.34);
    background: linear-gradient(135deg, #f59e0b, #ea580c);
    color: #fffbeb; font-size: 14px; font-weight: 700;
    display: grid; place-items: center; cursor: pointer; touch-action: manipulation;
  }

  .main {
    flex: 1; min-height: 0;
    padding: 10px 12px calc(68px + env(safe-area-inset-bottom));
  }
  .view.body { padding-right: 0; padding-bottom: 12px; }

  .chat-empty { margin-top: 3vh; padding: 0 4px; }
  .ce-logo { width: 46px; height: 46px; border-radius: 14px; font-size: 20px; margin-bottom: 10px; }
  .ce-title { font-size: 16px; }
  .ce-sub { font-size: 12px; }
  .ce-chips { gap: 8px; margin-top: 14px; }
  .chip { font-size: 12.5px; padding: 9px 13px; border-radius: 12px; touch-action: manipulation; }

  .chat-stream { padding: 2px 0 10px; }
  .turn { margin-bottom: 14px; gap: 6px; }
  .bubble-user { max-width: 88%; font-size: 14px; padding: 10px 14px; }

  .composer { padding-top: 6px; }
  .composer-inner {
    padding: 8px 10px 10px; border-radius: 16px;
    background: rgba(24, 17, 14, 0.94); border: 1px solid rgba(251, 191, 36, 0.20);
  }
  .dshint { display: none; }
  .ds-select { width: 100%; max-width: 100%; flex: 1; }
  .q-input :deep(.el-textarea__inner) { font-size: 16px; padding: 9px 11px; border-radius: 11px; }
  .voice-btn {
  flex: none; height: 46px; width: 46px;
  border-radius: 12px; border: 1px solid var(--line);
  background: rgba(255, 255, 255, .04); color: var(--text);
  font-size: 18px; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
  transition: all .15s ease; touch-action: manipulation;
}
.voice-btn:hover:not(:disabled) {
  border-color: var(--accent); background: rgba(245, 158, 11, .14);
}
.voice-btn.recording {
  border-color: #f87171; background: rgba(248, 113, 113, .22); color: #fecaca;
  animation: vpulse 1.2s ease-in-out infinite;
}
.voice-btn:disabled { opacity: .45; cursor: not-allowed; }
@keyframes vpulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(248, 113, 113, .45); }
  50% { box-shadow: 0 0 0 6px rgba(248, 113, 113, 0); }
}

.send-btn { height: 44px; min-width: 76px; padding: 0 16px; font-size: 14px; border-radius: 11px; }

  .hist-panel { padding: 14px 12px; }
  .hist-tools { justify-content: space-between; width: 100%; }
  .hcards { display: flex; }
  .dlg-foot .btn { flex: 1; height: 44px; }

  /* 底部固定 App TabBar */
  .m-tabbar {
    display: flex; position: fixed; left: 0; right: 0; bottom: 0; z-index: 60;
    padding: 6px 8px calc(6px + env(safe-area-inset-bottom));
    background: rgba(14, 10, 9, 0.94);
    backdrop-filter: blur(22px); -webkit-backdrop-filter: blur(22px);
    border-top: 1px solid rgba(251, 191, 36, 0.16);
    box-shadow: 0 -8px 28px rgba(0, 0, 0, 0.42);
  }
  .m-tab {
    flex: 1; min-height: 46px; border: none; background: transparent;
    color: var(--muted); border-radius: 12px; cursor: pointer;
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px;
    font-size: 11px; font-weight: 500; touch-action: manipulation;
    transition: color .15s, background .15s;
  }
  .m-tab svg { width: 20px; height: 20px; }
  .m-tab.active { color: #fde68a; background: rgba(245, 158, 11, 0.13); font-weight: 650; }
  .m-tab:active { transform: scale(0.95); }

  /* 底部账号抽屉 Bottom Sheet */
  .m-sheet-mask {
    position: fixed; inset: 0; z-index: 120;
    background: rgba(4, 3, 3, 0.72); backdrop-filter: blur(6px);
    display: flex; align-items: flex-end;
  }
  .m-sheet {
    width: 100%; border-radius: 22px 22px 0 0;
    padding: 12px 16px calc(18px + env(safe-area-inset-bottom));
    background: linear-gradient(165deg, #211713 0%, #140e0c 100%);
    border-top: 1px solid rgba(251, 191, 36, 0.24);
    box-shadow: 0 -20px 60px rgba(0, 0, 0, 0.65);
  }
  .m-sheet-handle {
    width: 38px; height: 4px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.30); margin: 0 auto 14px;
  }
  .m-sheet-user {
    display: flex; align-items: center; gap: 12px;
    padding: 12px; border-radius: 14px; margin-bottom: 12px;
    background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(251, 191, 36, 0.12);
  }
  .m-sheet-avatar {
    width: 44px; height: 44px; border-radius: 50%; flex-shrink: 0;
    background: linear-gradient(135deg, #f59e0b, #ea580c);
    display: grid; place-items: center; font-size: 18px; font-weight: 700; color: #fffbeb;
  }
  .m-sheet-meta { display: flex; flex-direction: column; gap: 3px; }
  .m-sheet-meta strong { font-size: 15.5px; color: var(--text); }
  .m-sheet-meta span { font-size: 12px; color: var(--muted); }
  .m-sheet-list {
    border-radius: 14px; overflow: hidden; margin-bottom: 10px;
    background: rgba(255, 255, 255, 0.03); border: 1px solid rgba(251, 191, 36, 0.12);
  }
  .m-sheet-item {
    width: 100%; min-height: 50px; padding: 0 14px;
    display: flex; align-items: center; justify-content: space-between;
    background: transparent; border: none; border-bottom: 1px solid rgba(251, 191, 36, 0.08);
    color: var(--text); font-size: 14.5px; font-weight: 500; text-decoration: none;
    cursor: pointer; touch-action: manipulation;
  }
  .m-sheet-item:last-child { border-bottom: none; }
  .m-sheet-item.danger { color: #fda4af; }
  .m-sheet-arrow { color: var(--muted); font-size: 18px; }
  .m-sheet-cancel {
    width: 100%; height: 46px; border-radius: 13px;
    background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(251, 191, 36, 0.14);
    color: var(--text); font-size: 14.5px; font-weight: 600; cursor: pointer;
  }
}
</style>
