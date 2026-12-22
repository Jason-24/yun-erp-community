<template>
  <el-popover trigger="click" placement="bottom-end" :width="226">
    <template #reference>
      <el-button class="display-button" :aria-label="t('显示设置')">
        <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.4">
          <path d="M2 5h3m4 0h7M2 13h7m4 0h3" /><circle cx="7" cy="5" r="2"/><circle cx="11" cy="13" r="2"/>
        </svg>{{ t('显示') }}
      </el-button>
    </template>
    <div class="display-settings">
      <span>{{ t('列表密度') }}</span>
      <div class="density">
        <button v-for="item in modes" :key="item.name" type="button"
          :aria-pressed="store.compactRows === item.compact"
          @click="store.setListDisplay(item.compact, store.productPhotos)">
          {{ t(item.name) }}
        </button>
      </div>
      <label>{{ t('商品缩略图') }}
        <el-switch size="small" :aria-label="t('商品缩略图')" :model-value="store.productPhotos"
          @change="store.setListDisplay(store.compactRows, Boolean($event))" />
      </label>
      <small>{{ t('应用到采集箱、上架记录和在线商品') }}</small>
    </div>
  </el-popover>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { useAppStore } from '@/stores/app'
const store = useAppStore()
const modes = [{ name:'标准', compact:false }, { name:'紧凑', compact:true }]
</script>

<style scoped>
.display-button svg { margin-right:6px; }
.display-settings { padding:2px; color:var(--erp-text-secondary); font-size:13px; }
.density { margin:9px 0; display:flex; padding:3px; background:var(--erp-hover); border-radius:7px; }
.density button { flex:1; padding:5px 0; border:0; border-radius:5px; background:none; cursor:pointer; color:inherit; font:inherit; }
.density button[aria-pressed=true] { background:var(--erp-surface); color:var(--erp-text); box-shadow:0 1px 3px #19191e12; }
label { display:flex; align-items:center; justify-content:space-between; padding-block:4px; }
small { display:block; padding:8px 0 2px; color:var(--erp-text-muted); font-size:11px; }
</style>
