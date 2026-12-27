<template>
  <div class="panel users-panel">
    <div class="panel-h">
      <h3>👥 账号管理 <span class="badge info">{{ users.length }} 个账号</span></h3>
      <div class="u-tools">
        <button class="btn sm ghost" :disabled="loading" @click="loadUsers">刷新</button>
        <button class="btn sm primary" @click="openCreate">+ 新建账号</button>
      </div>
    </div>

    <div v-if="loading && !users.length" class="empty">加载中…</div>
    <div v-else-if="!users.length" class="empty">暂无账号数据</div>

    <template v-else>
      <!-- 桌面端：表格 -->
      <div class="tablewrap desktop-only">
        <table class="tbl users-tbl">
          <thead>
            <tr>
              <th>用户名</th>
              <th>角色</th>
              <th>状态</th>
              <th>查询数</th>
              <th>数据源数</th>
              <th>创建时间</th>
              <th style="text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id">
              <td class="u-name">
                <span>{{ u.username }}</span>
                <span v-if="isSelf(u)" class="badge info self-tag">当前</span>
              </td>
              <td>
                <div class="role-cell">
                  <span class="badge" :class="roleBadge(u.role)">{{ roleLabel(u.role) }}</span>
                  <el-select
                    :model-value="u.role"
                    size="small"
                    class="role-select"
                    :disabled="isSelf(u) || busyUser === u.username"
                    @change="(val) => onChangeRole(u, val)"
                  >
                    <el-option label="普通用户 (user)" value="user" />
                    <el-option label="演示账号 (demo)" value="demo" />
                    <el-option label="管理员 (admin)" value="admin" />
                  </el-select>
                </div>
              </td>
              <td>
                <div class="status-cell">
                  <span class="badge" :class="u.disabled ? 'err' : 'ok'">
                    {{ u.disabled ? '已禁用' : '正常' }}
                  </span>
                  <el-switch
                    :model-value="!u.disabled"
                    size="small"
                    :disabled="isSelf(u) || busyUser === u.username"
                    @change="(val) => onToggleStatus(u, !val)"
                  />
                </div>
              </td>
              <td class="num">{{ u.query_count ?? 0 }}</td>
              <td class="num">{{ u.datasource_count ?? 0 }}</td>
              <td class="mono nowrap">{{ u.created_at }}</td>
              <td class="ops">
                <button class="linkbtn" :disabled="busyUser === u.username" @click="openReset(u)">
                  重置密码
                </button>
                <el-popconfirm
                  :title="`确认删除账号「${u.username}」？此操作不可恢复`"
                  @confirm="onDelete(u)"
                >
                  <template #reference>
                    <button
                      class="linkbtn danger"
                      :disabled="isSelf(u) || busyUser === u.username"
                    >
                      删除
                    </button>
                  </template>
                </el-popconfirm>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 移动端：卡片 -->
      <div class="ucards">
        <div v-for="u in users" :key="u.id" class="ucard">
          <div class="ucard-top">
            <div class="u-name">
              <span>{{ u.username }}</span>
              <span v-if="isSelf(u)" class="badge info self-tag">当前</span>
            </div>
            <div class="ucard-badges">
              <span class="badge" :class="roleBadge(u.role)">{{ roleLabel(u.role) }}</span>
              <span class="badge" :class="u.disabled ? 'err' : 'ok'">
                {{ u.disabled ? '已禁用' : '正常' }}
              </span>
            </div>
          </div>

          <div class="ucard-meta mono">
            <span>查询 {{ u.query_count ?? 0 }}</span>
            <span>· 数据源 {{ u.datasource_count ?? 0 }}</span>
            <span>· {{ u.created_at }}</span>
          </div>

          <div class="ucard-controls">
            <el-select
              :model-value="u.role"
              size="small"
              class="role-select"
              :disabled="isSelf(u) || busyUser === u.username"
              @change="(val) => onChangeRole(u, val)"
            >
              <el-option label="普通用户 (user)" value="user" />
              <el-option label="演示账号 (demo)" value="demo" />
              <el-option label="管理员 (admin)" value="admin" />
            </el-select>
            <el-switch
              :model-value="!u.disabled"
              size="small"
              :disabled="isSelf(u) || busyUser === u.username"
              @change="(val) => onToggleStatus(u, !val)"
            />
          </div>

          <div class="ucard-ops">
            <button class="linkbtn" :disabled="busyUser === u.username" @click="openReset(u)">
              重置密码
            </button>
            <el-popconfirm
              :title="`确认删除账号「${u.username}」？此操作不可恢复`"
              @confirm="onDelete(u)"
            >
              <template #reference>
                <button
                  class="linkbtn danger"
                  :disabled="isSelf(u) || busyUser === u.username"
                >
                  删除
                </button>
              </template>
            </el-popconfirm>
          </div>
        </div>
      </div>
    </template>

    <!-- 新建账号弹窗 -->
    <el-dialog v-model="createOpen" title="新建账号" width="420px">
      <el-form :model="createForm" label-position="top" class="u-form">
        <el-form-item label="用户名" required>
          <el-input
            v-model="createForm.username"
            placeholder="2~32位中文/英文/数字/._-"
            autocomplete="off"
          />
        </el-form-item>
        <el-form-item label="初始密码" required>
          <el-input
            v-model="createForm.password"
            type="password"
            show-password
            placeholder="至少 6 位"
            autocomplete="new-password"
          />
        </el-form-item>
        <el-form-item label="角色" required>
          <el-select v-model="createForm.role" style="width: 100%">
            <el-option label="普通用户 (user)" value="user" />
            <el-option label="演示账号 (demo)" value="demo" />
            <el-option label="管理员 (admin)" value="admin" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dlg-foot">
          <button class="btn ghost" @click="createOpen = false">取消</button>
          <button class="btn primary" :disabled="createSaving" @click="submitCreate">
            <span v-if="createSaving" class="dotspin"></span>创建
          </button>
        </div>
      </template>
    </el-dialog>

    <!-- 重置密码弹窗 -->
    <el-dialog v-model="resetOpen" :title="`重置密码 · ${resetTarget}`" width="400px">
      <el-form :model="resetForm" label-position="top" class="u-form">
        <el-form-item label="新密码" required>
          <el-input
            v-model="resetForm.new_password"
            type="password"
            show-password
            placeholder="6~128 位"
            autocomplete="new-password"
          />
        </el-form-item>
        <el-form-item label="确认新密码" required>
          <el-input
            v-model="resetForm.confirm"
            type="password"
            show-password
            placeholder="再次输入新密码"
            autocomplete="new-password"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="dlg-foot">
          <button class="btn ghost" @click="resetOpen = false">取消</button>
          <button class="btn primary" :disabled="resetSaving" @click="submitReset">
            <span v-if="resetSaving" class="dotspin"></span>确认重置
          </button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  adminListUsers,
  adminCreateUser,
  adminUpdateUserRole,
  adminUpdateUserStatus,
  adminResetUserPassword,
  adminDeleteUser,
} from '../api'

const props = defineProps({
  currentUsername: { type: String, default: '' },
})

const users = ref([])
const loading = ref(false)
const busyUser = ref('')

const isSelf = (u) => u.username === props.currentUsername

function roleLabel(role) {
  if (role === 'admin') return '管理员'
  if (role === 'demo') return '演示'
  return '普通用户'
}

function roleBadge(role) {
  if (role === 'admin') return 'warn'
  if (role === 'demo') return 'info'
  return 'muted'
}

async function loadUsers() {
  loading.value = true
  try {
    const { data } = await adminListUsers()
    users.value = data.items || []
  } catch { /* 拦截器已提示 */ } finally {
    loading.value = false
  }
}

// ---- 新建账号 ----
const createOpen = ref(false)
const createSaving = ref(false)
const createForm = reactive({ username: '', password: '', role: 'user' })

function openCreate() {
  createForm.username = ''
  createForm.password = ''
  createForm.role = 'user'
  createOpen.value = true
}

async function submitCreate() {
  const username = createForm.username.trim()
  if (!username) return ElMessage.warning('请填写用户名')
  if (!createForm.password || createForm.password.length < 6) {
    return ElMessage.warning('密码至少 6 位')
  }
  createSaving.value = true
  try {
    await adminCreateUser({
      username,
      password: createForm.password,
      role: createForm.role,
    })
    ElMessage.success(`账号 ${username} 已创建`)
    createOpen.value = false
    await loadUsers()
  } catch { /* 拦截器已提示 */ } finally {
    createSaving.value = false
  }
}

// ---- 切换角色 ----
async function onChangeRole(u, newRole) {
  if (newRole === u.role || isSelf(u)) return
  busyUser.value = u.username
  try {
    await adminUpdateUserRole(u.username, newRole)
    ElMessage.success(`已将 ${u.username} 角色更新为 ${roleLabel(newRole)}`)
    await loadUsers()
  } catch { /* 拦截器已提示 */ } finally {
    busyUser.value = ''
  }
}

// ---- 启用/禁用 ----
async function onToggleStatus(u, disabled) {
  if (isSelf(u)) return
  busyUser.value = u.username
  try {
    await adminUpdateUserStatus(u.username, disabled)
    ElMessage.success(disabled ? `已禁用 ${u.username}` : `已启用 ${u.username}`)
    await loadUsers()
  } catch { /* 拦截器已提示 */ } finally {
    busyUser.value = ''
  }
}

// ---- 重置密码 ----
const resetOpen = ref(false)
const resetSaving = ref(false)
const resetTarget = ref('')
const resetForm = reactive({ new_password: '', confirm: '' })

function openReset(u) {
  resetTarget.value = u.username
  resetForm.new_password = ''
  resetForm.confirm = ''
  resetOpen.value = true
}

async function submitReset() {
  if (!resetForm.new_password || resetForm.new_password.length < 6) {
    return ElMessage.warning('新密码至少 6 位')
  }
  if (resetForm.new_password !== resetForm.confirm) {
    return ElMessage.warning('两次输入的新密码不一致')
  }
  resetSaving.value = true
  try {
    await adminResetUserPassword(resetTarget.value, resetForm.new_password)
    ElMessage.success(`已重置 ${resetTarget.value} 的密码`)
    resetOpen.value = false
  } catch { /* 拦截器已提示 */ } finally {
    resetSaving.value = false
  }
}

// ---- 删除账号 ----
async function onDelete(u) {
  if (isSelf(u)) return
  busyUser.value = u.username
  try {
    await adminDeleteUser(u.username)
    ElMessage.success(`已删除账号 ${u.username}`)
    await loadUsers()
  } catch { /* 拦截器已提示 */ } finally {
    busyUser.value = ''
  }
}

onMounted(loadUsers)
</script>

<style scoped>
.users-panel { width: 100%; max-width: 1080px; margin: 0 auto; }
.u-tools { display: flex; align-items: center; gap: 8px; }
.u-name { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; color: var(--text); }
.self-tag { font-size: 10px; padding: 1px 6px; }
.role-cell, .status-cell { display: inline-flex; align-items: center; gap: 8px; }
.role-select { width: 138px; }
.role-select :deep(.el-select__wrapper) { min-height: 26px; border-radius: 8px !important; }
.nowrap { white-space: nowrap; }
.ops { text-align: right; white-space: nowrap; }
.ops .linkbtn { padding: 2px 8px; }

.u-form :deep(.el-form-item) { margin-bottom: 12px; }
.u-form :deep(.el-form-item__label) { padding-bottom: 4px !important; line-height: 1.4 !important; }
.dlg-foot { display: flex; justify-content: flex-end; gap: 10px; }
.dlg-foot .btn { min-width: 88px; }

.ucards { display: none; flex-direction: column; gap: 10px; }
.ucard {
  background: rgba(255, 255, 255, .03); border: 1px solid var(--line);
  border-radius: 14px; padding: 12px 13px; display: flex; flex-direction: column; gap: 8px;
}
.ucard-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ucard-badges { display: flex; gap: 6px; flex-wrap: wrap; }
.ucard-meta { display: flex; flex-wrap: wrap; gap: 4px 8px; font-size: 11px; color: var(--muted); }
.ucard-controls { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ucard-ops { display: flex; justify-content: flex-end; gap: 6px; border-top: 1px solid var(--line); padding-top: 6px; }

@media (max-width: 880px) {
  .users-panel { padding: 13px 12px; }
  .ucards { display: flex; }
  .dlg-foot .btn { flex: 1; }
}
</style>
