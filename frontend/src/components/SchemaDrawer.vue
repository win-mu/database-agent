<template>
  <el-drawer v-model="visible" title="🗂️ 数据库表结构（Schema 浏览器）" size="460px" direction="rtl">
    <div class="sd-toolbar">
      <el-input v-model="keyword" size="small" placeholder="搜索表名、字段名或注释…" clearable />
      <button class="btn sm" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新' }}</button>
    </div>

    <div v-if="loading" class="sd-empty">正在读取表结构…</div>
    <div v-else-if="error" class="sd-err">{{ error }}</div>
    <div v-else-if="!filteredTables.length" class="sd-empty">未找到匹配的数据表</div>

    <div v-else class="sd-list">
      <div v-for="t in filteredTables" :key="t.name" class="sd-table">
        <div class="sd-thead" @click="toggle(t.name)">
          <div class="sd-tname">
            <b>{{ t.name }}</b>
            <span v-if="t.comment" class="sd-tcomment">{{ t.comment }}</span>
          </div>
          <div class="sd-tmeta">
            <span class="badge info">{{ t.columns.length }} 列</span>
            <button type="button" class="linkbtn" @click.stop="$emit('insert', t.name)">填入</button>
          </div>
        </div>
        <div v-show="expanded[t.name] !== false" class="sd-cols">
          <div v-for="c in t.columns" :key="c.name" class="sd-col" @click="$emit('insert', `${t.name}.${c.name}`)">
            <span class="sd-cname mono">
              <span v-if="c.primary_key" class="sd-pk">PK</span>
              {{ c.name }}
            </span>
            <span class="sd-ctype mono">{{ c.type }}</span>
            <span v-if="c.comment" class="sd-ccomment">{{ c.comment }}</span>
          </div>
        </div>
      </div>

      <div v-if="foreignKeys.length" class="sd-fks">
        <div class="sd-fk-title">🔗 外键关联（ER 关系）</div>
        <div v-for="(fk, i) in foreignKeys" :key="i" class="sd-fk-row mono">
          {{ fk.table }}.{{ fk.column }} → {{ fk.ref_table }}.{{ fk.ref_column }}
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { fetchSchemaBrowser } from '../api'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  datasourceId: { type: [Number, String, null], default: null },
})
const emit = defineEmits(['update:modelValue', 'insert'])

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const loading = ref(false)
const error = ref('')
const keyword = ref('')
const tables = ref([])
const foreignKeys = ref([])
const expanded = reactive({})

const filteredTables = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return tables.value
  return tables.value.filter((t) => {
    if (t.name.toLowerCase().includes(kw) || (t.comment || '').toLowerCase().includes(kw)) return true
    return t.columns.some(
      (c) => c.name.toLowerCase().includes(kw) || (c.comment || '').toLowerCase().includes(kw)
    )
  })
})

function toggle(name) {
  expanded[name] = expanded[name] === false ? true : false
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const { data } = await fetchSchemaBrowser(props.datasourceId)
    tables.value = data.tables || []
    foreignKeys.value = data.foreign_keys || []
  } catch (e) {
    error.value = e.response?.data?.detail || '读取表结构失败'
  } finally {
    loading.value = false
  }
}

watch(visible, (v) => {
  if (v) load()
})
watch(() => props.datasourceId, () => {
  if (visible.value) load()
})
</script>

<style scoped>
.sd-toolbar { display: flex; gap: 8px; margin-bottom: 12px; }
.sd-empty { color: var(--muted); text-align: center; padding: 28px 0; font-size: 13px; }
.sd-err { color: #f87171; padding: 12px; border: 1px solid rgba(248, 113, 113, .3); border-radius: 10px; font-size: 13px; }
.sd-list { display: flex; flex-direction: column; gap: 10px; }
.sd-table { border: 1px solid var(--line); border-radius: 12px; overflow: hidden; background: rgba(255, 255, 255, .02); }
.sd-thead {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 10px 12px; cursor: pointer; background: rgba(255, 255, 255, .03);
}
.sd-tname { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.sd-tcomment { font-size: 11.5px; color: var(--muted); }
.sd-tmeta { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.sd-cols { border-top: 1px solid var(--line); padding: 6px 10px; display: flex; flex-direction: column; gap: 4px; }
.sd-col {
  display: flex; align-items: center; gap: 8px; padding: 4px 6px;
  border-radius: 6px; font-size: 12px; cursor: pointer;
}
.sd-col:hover { background: rgba(245, 158, 11, .08); }
.sd-cname { color: var(--text); font-weight: 500; }
.sd-pk {
  display: inline-block; padding: 0 4px; margin-right: 4px; font-size: 10px;
  border-radius: 4px; background: rgba(245, 158, 11, .2); color: #fbbf24;
}
.sd-ctype { color: var(--muted); font-size: 11px; }
.sd-ccomment { color: #9e8a79; font-size: 11px; margin-left: auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 150px; }
.sd-fks { margin-top: 6px; padding: 10px 12px; border: 1px dashed var(--line); border-radius: 10px; }
.sd-fk-title { font-size: 12px; font-weight: 600; margin-bottom: 6px; color: #fbbf24; }
.sd-fk-row { font-size: 11.5px; color: var(--muted); padding: 2px 0; }
</style>
