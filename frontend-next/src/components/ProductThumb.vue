<template>
  <span class="thumbnail">
    <img v-if="url && !failed" :src="url" alt="" referrerpolicy="no-referrer" @error="failed = true" />
    <el-icon v-else><Picture /></el-icon>
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Picture } from '@element-plus/icons-vue'
import { imagePreviewUrl } from '@/api/client'
const props = defineProps<{ src?: string }>()
const failed = ref(false)
const url = computed(() => imagePreviewUrl(props.src))
watch(url, () => failed.value = false)
</script>

<style scoped>
.thumbnail {
  width:var(--thumb-size, 46px); aspect-ratio:1; flex:none; border-radius:9px;
  overflow:hidden; display:grid; place-items:center; background:var(--erp-surface-subtle);
  color:var(--erp-text-muted); font-size:19px; box-shadow:inset 0 0 0 1px var(--erp-border-light);
}
.thumbnail img { width:100%; height:100%; object-fit:cover; }
</style>
