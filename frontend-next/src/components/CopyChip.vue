<template>
  <button
    v-if="text"
    type="button"
    class="copy-chip mono"
    :class="{ copied }"
    :title="t('点击复制')"
    @click.stop="copy"
  >
    <span class="chip-text">{{ text }}</span>
    <el-icon class="chip-icon"><Check v-if="copied" /><CopyDocument v-else /></el-icon>
  </button>
  <span v-else class="chip-empty">—</span>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { Check, CopyDocument } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { t } from '@/i18n'

const props = defineProps<{ text?: string | number | null }>()
const copied = ref(false)
let timer = 0

async function copy() {
  const val = String(props.text ?? '').trim()
  if (!val) return
  try {
    await navigator.clipboard.writeText(val)
    copied.value = true
    window.clearTimeout(timer)
    timer = window.setTimeout(() => { copied.value = false }, 1500)
    ElMessage.success(t('已复制到剪贴板'))
  } catch {
    ElMessage.warning(val)
  }
}
</script>

<style scoped>
.copy-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 1px 5px;
  margin: -1px -5px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: inherit;
  font-size: inherit;
  cursor: pointer;
  transition: background-color 0.12s ease, color 0.12s ease;
}
.copy-chip:hover {
  background: var(--erp-hover);
  color: var(--erp-text);
}
.chip-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.chip-icon {
  font-size: 12px;
  color: var(--erp-text-muted);
  opacity: 0;
  transition: opacity 0.12s ease;
}
.copy-chip:hover .chip-icon,
.copy-chip.copied .chip-icon {
  opacity: 1;
}
.copy-chip.copied .chip-icon {
  color: var(--erp-green);
}
.chip-empty {
  color: var(--erp-text-muted);
}
</style>
