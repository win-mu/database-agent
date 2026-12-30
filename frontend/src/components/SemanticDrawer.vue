<template>
  <el-drawer v-model="visible" title="📚 语义字典与收藏查询" size="500px" direction="rtl">
    <div class="sm-tabs">
      <button type="button" class="sm-tab" :class="{ active: activeTab === 'semantic' }" @click="activeTab = 'semantic'">
        业务语义字典 <span class="badge info">{{ rules.length }}</span>
      </button>
      <button type="button" class="sm-tab" :class="{ active: activeTab === 'saved' }" @click="activeTab = 'saved'">
        收藏查询 <span class="badge info">{{ savedList.length }}</span>
      </button>
    </div>

    <!-- ===== Tab 1: 语义字典 ===== -->
    <div v-if="activeTab === 'semantic'" class="sm-pane">
      <div class="sm-tip">定义业务口径与字段映射，AI 生成 SQL 时会自动注入当前数据源的语义规则。</div>

      <form class="sm-form" @submit.prevent="submitRule">
        <el-input v-model="ruleForm.term" size="small" placeholder="业务术语，如：高价值客户 / 有效订单" />
        <el-input v-model="ruleForm.definition" size="small" placeholder="口径说明，如：近 90 天累计消费超过 5000 元" />
        <el-input v-model="ruleForm.sql_hint" size="small" placeholder="SQL 提示（可选），如：status = 'paid' AND amount > 5000" />
        <div class="sm-form-foot">
          <button type="button" class="btn sm" :disabled="loadingRules" @click="loadRules">刷新</button>
          <button type="submit" class="btn sm primary" :disabled="savingRule || !ruleForm.term.trim() || !ruleForm.definition.trim()">
            {{ savingRule ? '保存中…' : '+ 添加语义规则' }}
          </button>
        </div>
      </form>

      <div v-if="loadingRules" class="sm-empty">加载语义规则中…</div>
      <div v-else-if="!rules.length" class="sm-empty">当前数据源暂无业务语义规则</div>
      <div v-else class="sm-list">
        <div v-for="r in rules" :key="r.id" class="sm-card">
          <div class="sm-card-head">
            <b class="sm-term">{{ r.term }}</b>
            <el-popconfirm title="删除这条语义规则？" @confirm="removeRule(r.id)">
              <template #reference>
                <button type="button" class="linkbtn danger">删除</button>
              </template>
            </el-popconfirm>
          </div>
          <div class="sm-def">{{ r.definition }}</div>
          <div v-if="r.sql_hint" class="sm-sql mono">{{ r.sql_hint }}</div>
        </div>
      </div>
    </div>

    <!-- ===== Tab 2: 收藏查询 ===== -->
    <div v-else class="sm-pane">
      <div class="sm-tip">把常用分析问题与校验通过的 SQL 收藏起来，随时一键回填复查。</div>

      <form class="sm-form" @submit.prevent="submitSaved">
        <el-input v-model="savedForm.title" size="small" placeholder="收藏名称，如：各部门月度薪资汇总" />
        <el-input v-model="savedForm.question" size="small" placeholder="对应自然语言提问" />
        <el-input v-model="savedForm.sql" type="textarea" :rows="2" size="small" placeholder="只读 SELECT SQL" />
        <div class="sm-form-foot">
          <button type="button" class="btn sm" :disabled="loadingSaved" @click="loadSaved">刷新</button>
          <button type="submit" class="btn sm primary" :disabled="savingQuery || !savedForm.title.trim() || !savedForm.sql.trim()">
            {{ savingQuery ? '保存中…' : '⭐ 新增收藏' }}
          </button>
        </div>
      </form>

      <div v-if="loadingSaved" class="sm-empty">加载收藏列表中…</div>
      <div v-else-if="!savedList.length" class="sm-empty">暂无收藏查询</div>
      <div v-else class="sm-list">
        <div v-for="q in savedList" :key="q.id" class="sm-card">
          <div class="sm-card-head">
            <b class="sm-term">{{ q.title }}</b>
            <div class="sm-card-ops">
              <button type="button" class="linkbtn" @click="useQuery(q)">填入提问</button>
              <button type="button" class="linkbtn" @click="copySql(q.sql)">复制 SQL</button>
              <el-popconfirm title="删除这条收藏？" @confirm="removeSaved(q.id)">
                <template #reference>
                  <button type="button" class="linkbtn danger">删除</button>
                </template>
              </el-popconfirm>
            </div>
          </div>
          <div v-if="q.question" class="sm-def">{{ q.question }}</div>
          <div class="sm-sql mono">{{ q.sql }}</div>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  listSemanticRules,
  addSemanticRule,
  deleteSemanticRule,
  listSavedQueries,
  addSavedQuery,
  deleteSavedQuery,
} from '../api'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  datasourceId: { type: [Number, String, null], default: null },
})
const emit = defineEmits(['update:modelValue', 'use-query'])

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const activeTab = ref('semantic')
const rules = ref([])
const savedList = ref([])
const loadingRules = ref(false)
const loadingSaved = ref(false)
const savingRule = ref(false)
const savingQuery = ref(false)

const ruleForm = reactive({ term: '', definition: '', sql_hint: '' })
const savedForm = reactive({ title: '', question: '', sql: '' })

async function loadRules() {
  loadingRules.value = true
  try {
    const { data } = await listSemanticRules(props.datasourceId)
    rules.value = data.items || []
  } catch {
    // intercepted
  } finally {
    loadingRules.value = false
  }
}

async function loadSaved() {
  loadingSaved.value = true
  try {
    const { data } = await listSavedQueries()
    savedList.value = data.items || []
  } catch {
    // intercepted
  } finally {
    loadingSaved.value = false
  }
}

async function submitRule() {
  if (!ruleForm.term.trim() || !ruleForm.definition.trim()) return
  savingRule.value = true
  try {
    await addSemanticRule({
      datasource_id: props.datasourceId ?? null,
      term: ruleForm.term.trim(),
      definition: ruleForm.definition.trim(),
      sql_hint: ruleForm.sql_hint.trim(),
    })
    ruleForm.term = ''
    ruleForm.definition = ''
    ruleForm.sql_hint = ''
    ElMessage.success('语义规则已添加')
    await loadRules()
  } catch {
    // intercepted
  } finally {
    savingRule.value = false
  }
}

async function removeRule(id) {
  try {
    await deleteSemanticRule(id)
    ElMessage.success('已删除语义规则')
    await loadRules()
  } catch {
    // intercepted
  }
}

async function submitSaved() {
  if (!savedForm.title.trim() || !savedForm.sql.trim()) return
  savingQuery.value = true
  try {
    await addSavedQuery({
      title: savedForm.title.trim(),
      question: savedForm.question.trim() || savedForm.title.trim(),
      sql: savedForm.sql.trim(),
      datasource_id: props.datasourceId ?? null,
      chart_type: 'table',
    })
    savedForm.title = ''
    savedForm.question = ''
    savedForm.sql = ''
    ElMessage.success('已收藏查询')
    await loadSaved()
  } catch {
    // intercepted
  } finally {
    savingQuery.value = false
  }
}

async function removeSaved(id) {
  try {
    await deleteSavedQuery(id)
    ElMessage.success('已删除收藏')
    await loadSaved()
  } catch {
    // intercepted
  }
}

function useQuery(q) {
  emit('use-query', q.question || q.title)
  visible.value = false
}

async function copySql(sql) {
  try {
    await navigator.clipboard.writeText(sql)
    ElMessage.success('SQL 已复制')
  } catch {
    ElMessage.warning('请手动复制 SQL')
  }
}

watch(visible, (v) => {
  if (v) {
    loadRules()
    loadSaved()
  }
})
watch(() => props.datasourceId, () => {
  if (visible.value) loadRules()
})
</script>

<style scoped>
.sm-tabs {
  display: flex; gap: 8px; margin-bottom: 12px;
  border-bottom: 1px solid var(--line); padding-bottom: 10px;
}
.sm-tab {
  flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  padding: 8px 12px; border-radius: 10px; border: 1px solid var(--line);
  background: rgba(255, 255, 255, .02); color: var(--text-2);
  font-size: 13px; cursor: pointer; transition: all .15s;
}
.sm-tab.active {
  border-color: rgba(245, 158, 11, .45);
  background: rgba(245, 158, 11, .12);
  color: #fde68a; font-weight: 600;
}
.sm-pane { display: flex; flex-direction: column; gap: 12px; }
.sm-tip { font-size: 12px; color: var(--muted); line-height: 1.5; }
.sm-form {
  display: flex; flex-direction: column; gap: 8px;
  padding: 12px; border: 1px solid var(--line); border-radius: 12px;
  background: rgba(255, 255, 255, .025);
}
.sm-form-foot { display: flex; justify-content: flex-end; gap: 8px; margin-top: 2px; }
.sm-empty { color: var(--muted); text-align: center; padding: 26px 0; font-size: 13px; }
.sm-list { display: flex; flex-direction: column; gap: 10px; }
.sm-card {
  border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px;
  background: rgba(255, 255, 255, .02); display: flex; flex-direction: column; gap: 6px;
}
.sm-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.sm-term { color: var(--text); font-size: 13.5px; }
.sm-card-ops { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
.sm-def { font-size: 12.5px; color: var(--text-2); line-height: 1.5; }
.sm-sql {
  font-size: 11.5px; color: #fcd34d; background: rgba(0, 0, 0, .28);
  border: 1px solid rgba(251, 191, 36, .14); border-radius: 8px;
  padding: 6px 8px; white-space: pre-wrap; word-break: break-all;
}
</style>
