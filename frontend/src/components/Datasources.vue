<template>
  <div class="ds">
    <div class="head">
      <span class="tip">接入其他 MySQL 数据库（密码加密存储、永不回显；建议使用只读账号）</span>
      <el-button type="primary" size="small" @click="openForm">+ 添加数据源</el-button>
    </div>

    <el-table :data="items" v-loading="loading" stripe>
      <el-table-column prop="name" label="名称" width="140" />
      <el-table-column label="地址" width="180">
        <template #default="{ row }">{{ row.host }}:{{ row.port }}</template>
      </el-table-column>
      <el-table-column prop="username" label="用户" width="110" />
      <el-table-column prop="dbname" label="数据库" width="130" />
      <el-table-column label="密码" width="70">
        <template>****</template>
      </el-table-column>
      <el-table-column label="最近测试" min-width="240">
        <template #default="{ row }">
          <template v-if="row.last_test_ok != null">
            <el-tag size="small" :type="row.last_test_ok ? 'success' : 'danger'">
              {{ row.last_test_ok ? '连通' : '失败' }}
            </el-tag>
            <span class="msg">{{ row.last_test_msg }}</span>
          </template>
          <span v-else class="msg">未测试</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="150" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" :loading="testingId === row.id"
                     @click="testOne(row)">测试</el-button>
          <el-popconfirm title="删除该数据源？" @confirm="remove(row)">
            <template #reference>
              <el-button link type="danger">删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dlg" title="添加数据源（仅支持 MySQL）" width="520px">
      <el-alert type="warning" :closable="false" class="warn"
        title="安全提示：平台对查询强制只读校验（SELECT + LIMIT），仍建议为对方数据库创建只读账号："
        description="CREATE USER 'nl2sql'@'%' IDENTIFIED BY 'xxx'; GRANT SELECT ON 库名.* TO 'nl2sql'@'%';" />
      <el-form :model="form" label-width="90px">
        <el-form-item label="名称" required>
          <el-input v-model="form.name" placeholder="如：客户订单库" />
        </el-form-item>
        <el-form-item label="主机" required>
          <el-input v-model="form.host" placeholder="如 1.2.3.4 或 db.example.com" />
        </el-form-item>
        <el-form-item label="端口" required>
          <el-input-number v-model="form.port" :min="1" :max="65535" style="width: 160px" />
        </el-form-item>
        <el-form-item label="用户名" required>
          <el-input v-model="form.username" autocomplete="off" />
        </el-form-item>
        <el-form-item label="密码" required>
          <el-input v-model="form.password" type="password" show-password />
        </el-form-item>
        <el-form-item label="数据库名" required>
          <el-input v-model="form.dbname" placeholder="如 order_db" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="create">
          测试并保存
        </el-button>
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
.head { display: flex; justify-content: space-between; align-items: center;
        margin-bottom: 12px; }
.tip { font-size: 13px; color: #909399; }
.warn { margin-bottom: 14px; }
.msg { font-size: 12px; color: #909399; margin-left: 6px; }
</style>
