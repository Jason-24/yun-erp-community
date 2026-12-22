<template>
  <dialog ref="dialog" :aria-label="t('搜索与快捷操作')" class="command" @click.self="close" @close="query = ''">
    <div>
      <div class="erp-global-search">
        <el-icon><Search /></el-icon>
        <input ref="input" v-model="query" :placeholder="t('搜索商品、SKU、页面或操作…')" :aria-label="t('搜索商品或跳转页面')"
          autocomplete="off" role="combobox" aria-expanded="true" aria-controls="command-list"
          :aria-activedescendant="'command-' + current" @keydown="handleKey" />
        <button class="escape" type="button" :aria-label="t('关闭搜索')" @click="close">Esc</button>
      </div>
      <div id="command-list" role="listbox" :aria-label="t('快捷操作')">
        <template v-for="(entry, i) in matches" :key="entry.key">
          <p v-if="matches[i-1]?.group !== entry.group" role="presentation">{{ entry.group }}</p>
          <button :id="'command-' + i" :aria-selected="i === current" role="option" type="button"
            tabindex="-1" @mousemove="current = i" @click="execute(entry)">
            <el-icon><component :is="entry.icon" /></el-icon>
            <span>{{ entry.label }}</span>
            <small>{{ entry.hint }}</small>
            <span class="return" v-if="i === current">↵</span>
          </button>
        </template>
      </div>
      <footer><kbd>↑</kbd><kbd>↓</kbd> {{ t('选择') }} <kbd>Enter</kbd> {{ t('打开') }} <kbd>Esc</kbd> {{ t('关闭') }}</footer>
    </div>
  </dialog>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, nextTick, ref, watch, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bell, Moon, Search, Sunny } from '@element-plus/icons-vue'
import { useAppStore } from '@/stores/app'

type Page = { label: string; path: string; icon: Component }
type Entry = { key: string; label: string; hint: string; icon: Component; group: string; run: () => void }
const props = defineProps<{ pages: Page[] }>()
const emit = defineEmits<{ notices: [] }>()
const dialog = ref<HTMLDialogElement>()
const input = ref<HTMLInputElement>()
const current = ref(0)
const query = ref('')
const router = useRouter()
const route = useRoute()
const store = useAppStore()

function open() {
  if (!dialog.value?.open) {
    query.value = ''
    current.value = 0
    dialog.value?.showModal()
  }
  input.value?.focus()
  input.value?.select()
}
function close() { dialog.value?.close() }
defineExpose({ open })

const matches = computed<Entry[]>(() => {
  const term = query.value.trim()
  const needle = term.toLocaleLowerCase()
  const actions: Entry[] = [
    { key:'theme', label:store.darkMode ? t('切换亮色模式') : t('切换暗色模式'),
      icon:store.darkMode ? Sunny : Moon, group:t('快捷操作'), hint:t('外观'), run:() => store.toggleTheme() },
    { key:'notices', label:t('系统公告'), icon:Bell, group:t('快捷操作'), hint:t('通知'), run:() => emit('notices') },
  ]
  const navigation = props.pages.map(p => ({
    key:p.path, label:t(p.label), icon:p.icon, hint:p.path === route.path ? t('当前页面') : '',
    group:t('前往页面'), run:() => router.push(p.path),
  }))
  const results: Entry[] = [...actions, ...navigation].filter(item =>
    item.label.toLocaleLowerCase().includes(needle) || item.key.includes(needle))
  if (!term) return results
  const target = ['/publish','/online-products'].includes(route.path) ? route.path : '/collect'
  const search = props.pages.filter(p => ['/collect','/online-products','/publish'].includes(p.path))
    .sort((a,b) => Number(b.path === target) - Number(a.path === target))
    .map(p => ({
      key:'search' + p.path, group:t('搜索业务数据'), label:t('搜索 “{term}”', { term }), hint:t(p.label), icon:Search,
      run:() => router.push({ path:p.path, query:{ keyword:term, _t:String(Date.now()) } }),
    }))
  return [...results, ...search]
})
watch(query, () => {
  current.value = 0
  const list = dialog.value?.querySelector('#command-list')
  if (list) list.scrollTop = 0
})
function execute(entry: Entry) {
  close()
  entry.run()
}
function handleKey(event: KeyboardEvent) {
  if (event.isComposing || !matches.value.length) return
  if (event.key === 'Enter') {
    event.preventDefault()
    execute(matches.value[current.value])
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const length = matches.value.length
    current.value = (current.value + (event.key === 'ArrowDown' ? 1 : -1) + length) % length
    nextTick(() => document.getElementById('command-' + current.value)?.scrollIntoView({ block:'nearest' }))
  }
}
watch(() => route.fullPath, close)
</script>

<style scoped>
.command {
  width:min(560px,94vw); margin:clamp(20px,15vh,170px) auto auto; border:1px solid var(--erp-border);
  padding:0; border-radius:14px; background:var(--erp-surface); color:var(--erp-text);
  box-shadow:0 16px 72px #11132132, 0 4px 12px #11132112; overflow:hidden;
}
.command::backdrop { background:rgba(22,22,34,.27); backdrop-filter:blur(2px); }
.erp-global-search { display:flex; align-items:center; gap:12px; padding:17px 19px; border-bottom:1px solid var(--erp-border); color:var(--erp-text-muted); font-size:19px; }
input { width:100%; min-width:0; font:inherit; font-size:15px; border:none; color:var(--erp-text); background:transparent; outline:none; }
input::placeholder { color:var(--erp-text-muted); }
button { color:inherit; cursor:pointer; border:none; background:none; font:inherit; }
.escape,kbd { font:12px 'Segoe UI',sans-serif; background:var(--erp-surface-subtle); border:1px solid var(--erp-border); padding:2px 6px; border-radius:5px; }
#command-list { padding:5px 7px 9px; overflow:auto; max-height:min(50vh,388px); }
p { font-size:12px; margin:13px 12px 7px; color:var(--erp-text-muted); }
[role=option] { display:flex; width:100%; align-items:center; gap:11px; border-radius:6px; padding:0 12px; height:37px; text-align:left; }
[role=option] .el-icon { color:var(--erp-text-secondary); font-size:16px; }
[role=option] span:first-of-type { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
[role=option][aria-selected=true] { background:var(--erp-active); }
[role=option][aria-selected=true] .el-icon { color:var(--erp-blue); }
small { margin-left:auto; font-size:12px; color:var(--erp-text-muted); white-space:nowrap; }
.return { color:var(--erp-text-secondary); font-size:16px; }
footer { display:flex; align-items:center; gap:4px; padding:10px 17px; color:var(--erp-text-muted); border-top:1px solid var(--erp-border); font-size:12px; }
kbd { margin:0 1px 0 7px; padding:1px 5px; }
kbd:first-child, kbd:nth-child(2) { margin-left:0; }
</style>
