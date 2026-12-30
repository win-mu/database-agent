<template>
  <div class="ds">
    <div class="panel">
      <div class="panel-h">
        <h3>🔌 数据源 <span class="badge info">{{ items.length }}</span></h3>
        <button class="btn primary sm" @click="openForm">+ 添加数据源</button>
      </div>
      <p class="hint tip">
        没有公网 MySQL？① 对话页直接可用<b>默认库</b>与<b>🌟 公共只读体验库</b>；② 点对话页<b>「🦆 传 Excel/CSV 直查」</b>秒级分析本地表格（每人最多保留 3 个、每小时限 5 次）；③ 如需连接本机 MySQL，可通过 cpolar / ngrok / frp 内网穿透后填入公网地址（建议只读账号）。
      </p>

      <div v-if="loading" class="empty">加载中…</div>
      <div v-else-if="!items.length" class="empty">还没有接入数据源，点右上角「+ 添加数据源」</div>
      <template v-else>
        <!-- 桌面端：表格 -->
        <div class="tablewrap desktop-only">
          <table class="tbl">
            <thead>
              <tr>
                <th>名称</th><th>地址</th><th>用户</th><th>数据库</th><th>密码</th><th>最近测试</th>
                <th style="text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in items" :key="row.id">
                <td class="name">
                  {{ row.name }}
                  <span v-if="row.is_public" class="badge ok" style="margin-left:6px">公共只读</span>
                </td>
                <td class="mono">{{ row.host === 'duckdb' ? 'DuckDB 本地文件' : `${row.host}:${row.port}` }}</td>
                <td>{{ row.username }}</td>
                <td class="mono">{{ row.dbname }}</td>
                <td class="mono muted">****</td>
                <td>
                  <template v-if="row.last_test_ok != null">
                    <span class="badge" :class="row.last_test_ok ? 'ok' : 'err'">
                      {{ row.last_test_ok ? '连通' : '失败' }}
                    </span>
                    <span class="testmsg">{{ row.last_test_msg }}</span>
                  </template>
                  <span v-else class="testmsg muted">未测试</span>
                </td>
                <td class="ops">
                  <button class="linkbtn" :disabled="testingId === row.id" @click="testOne(row)">
                    {{ testingId === row.id ? '测试中…' : '测试' }}
                  </button>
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
              <span class="mono">{{ row.host }}:{{ row.port }}</span>
              <span>· {{ row.username }} / {{ row.dbname }}</span>
            </div>
            <div v-if="row.last_test_msg" class="dcard-msg">{{ row.last_test_msg }}</div>
            <div class="dcard-ops">
              <button class="btn sm ghost" :disabled="testingId === row.id" @click="testOne(row)">
                {{ testingId === row.id ? '测试中…' : '测试连接' }}
              </button>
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
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const emit = defineEmits(['changed'])

const loading = ref(false)
const items = ref([])
const isAdmin = (localStorage.getItem('nl2sql_role') || '') === 'admin'
const dlg = ref(false)
const saving = ref(false)
const testingId = ref(0)
const form = reactive({
  name: '', host: '', port: 3306,
  username: '', password: '', dbname: '',
})

async function load() {
  loading.value = true
  try {
    const { data } = await api.get('/datasources')
    items.value = data.items
  } finally {
    loading.value = false
  }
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

@media (max-width: 880px) {
  .dcards { display: flex; }
}
@media (max-width: 560px) {
  .dlg-foot .btn { flex: 1; }
}
</style>
