<template>
  <el-select v-model="language" :aria-label="t('目标语言')" style="width: 180px">
    <el-option :label="t('俄语 (ru)')" value="ru" />
    <el-option :label="t('中文 (zh)')" value="zh" />
    <el-option :label="t('英语 (en)')" value="en" />
  </el-select>
</template>

<script setup lang="ts">
import { t } from '@/i18n'

// Output language is a property of the request, independent of the interface locale.
const language = defineModel<string>({ required: true })
</script>
