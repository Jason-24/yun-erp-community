<template>
  <el-dropdown trigger="click" placement="bottom-end" @command="setLocale">
    <button type="button" class="language-switch" :class="{ compact }"
      :aria-label="t('界面语言') + ' · ' + language.name" :title="t('界面语言')">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
        <circle cx="12" cy="12" r="9.5" />
        <ellipse cx="12" cy="12" rx="4.3" ry="9.5" />
        <path d="M2.5 12h19" />
      </svg>
      <span v-if="!compact">{{ language.name }}</span>
    </button>
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item v-for="(item, code) in languages" :key="code" :command="code">
          <span :lang="code" class="language-name">{{ item.name }}</span>
          <el-icon v-if="locale === code" color="var(--erp-blue)"><Check /></el-icon>
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup lang="ts">
import { Check } from '@element-plus/icons-vue'
import { language, languages, locale, setLocale, t } from '@/i18n'

defineProps<{ compact?: boolean }>()
</script>

<style scoped>
.language-switch {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 29px;
  padding: 0 7px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--erp-text-secondary);
  cursor: pointer;
  font: inherit;
}
.language-switch.compact { width: 29px; padding: 0; }
.language-switch:hover { color: var(--erp-text); background: var(--erp-hover); }
.language-name { min-width: 85px; }
</style>
