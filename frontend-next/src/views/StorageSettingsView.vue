<template>
  <div class="erp-page erp-page--scroll" v-loading="loading">
    <div class="settings-shell">
      <header class="erp-heading">
        <div class="page-head-title">
          <h1>{{ t('图片存储与图床设置') }}</h1>
        </div>
        <el-tag :type="usage.publishReady ? 'success' : 'warning'" size="small" effect="light">
          {{ usage.publishReady ? t('可公网发布') : t('发布前需配置公网域名/云存储') }}
        </el-tag>
      </header>

      <div class="erp-card">
        <p class="head-sub" style="margin: 0 0 14px">
          {{ t('Ozon 要求商品图片为公网可访问 URL；编辑阶段先落本地草稿，发布时自动上传至所选存储') }}
        </p>

        <el-alert
          v-for="(w, i) in usage.warnings || []"
          :key="i"
          :title="t(w)"
          type="warning"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
        />

        <el-form :model="form" :label-position="compactList ? 'top' : 'right'" label-width="130px" size="small">
          <el-form-item :label="t('存储方式')">
            <el-radio-group v-model="form.storageType">
              <el-radio-button value="local">{{ t('本地存储') }}</el-radio-button>
              <el-radio-button value="qiniu">{{ t('七牛云 Kodo') }}</el-radio-button>
              <el-radio-button value="tencent">{{ t('腾讯云 COS') }}</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <template v-if="form.storageType === 'local'">
            <el-form-item :label="t('公网访问域名')">
              <el-input v-model="form.imageBaseUrl" :placeholder="t('如 https://img.yourdomain.com（反向代理到本服务）')" />
            </el-form-item>
          </template>

          <template v-else-if="form.storageType === 'qiniu'">
            <el-form-item label="Access Key"><el-input v-model="form.qiniuAccessKey" /></el-form-item>
            <el-form-item label="Secret Key"><el-input v-model="form.qiniuSecretKey" type="password" show-password :placeholder="t('留空不修改已有密钥')" /></el-form-item>
            <el-form-item :label="t('Bucket 空间名')"><el-input v-model="form.qiniuBucket" /></el-form-item>
            <el-form-item :label="t('外链域名')"><el-input v-model="form.qiniuDomain" placeholder="https://cdn.example.com" /></el-form-item>
          </template>

          <template v-else-if="form.storageType === 'tencent'">
            <el-form-item label="SecretId"><el-input v-model="form.tencentSecretId" /></el-form-item>
            <el-form-item label="SecretKey"><el-input v-model="form.tencentSecretKey" type="password" show-password :placeholder="t('留空不修改已有密钥')" /></el-form-item>
            <el-form-item :label="t('Bucket 名称')"><el-input v-model="form.tencentBucket" placeholder="example-1250000000" /></el-form-item>
            <el-form-item :label="t('所属地域 Region')"><el-input v-model="form.tencentRegion" placeholder="ap-guangzhou" /></el-form-item>
            <el-form-item :label="t('自定义域名')"><el-input v-model="form.tencentDomain" :placeholder="t('可选：https://cos.example.com')" /></el-form-item>
          </template>

          <el-divider />
          <el-form-item :label="t('自动压缩图片')">
            <el-switch v-model="form.autoCompress" />
          </el-form-item>
          <el-row :gutter="12" v-if="form.autoCompress">
            <el-col :xs="24" :sm="12">
              <el-form-item :label="t('最大边长 (px)')">
                <el-input-number v-model="form.compressMaxEdge" :min="600" :max="4096" :step="100" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12">
              <el-form-item :label="t('JPEG 质量')">
                <el-input-number v-model="form.compressQuality" :min="50" :max="100" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-form-item>
            <el-button type="primary" :loading="saving" @click="saveConfig">{{ t('保存设置') }}</el-button>
            <el-button :loading="testing" @click="testConfig">{{ t('测试存储连接') }}</el-button>
          </el-form-item>
        </el-form>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { erpApi } from '@/api/erp'
import { useProductListLayout } from '@/composables/useProductListLayout'

defineOptions({ name: 'StorageSettings' })

const { compactList } = useProductListLayout()

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const usage = ref<any>({})

const form = reactive({
  storageType: 'local',
  imageBaseUrl: '',
  qiniuAccessKey: '',
  qiniuSecretKey: '',
  qiniuBucket: '',
  qiniuDomain: '',
  tencentSecretId: '',
  tencentSecretKey: '',
  tencentBucket: '',
  tencentRegion: '',
  tencentDomain: '',
  autoCompress: true,
  compressMaxEdge: 1600,
  compressQuality: 85,
})

async function loadData() {
  loading.value = true
  try {
    const [cfgRes, useRes] = await Promise.all([erpApi.getStorageConfig(), erpApi.getStorageUsage()])
    if (cfgRes.code === 200 && cfgRes.data) {
      Object.assign(form, cfgRes.data)
    }
    if (useRes.code === 200 && useRes.data) {
      usage.value = useRes.data
    }
  } finally {
    loading.value = false
  }
}

async function saveConfig() {
  saving.value = true
  try {
    const res = await erpApi.updateStorageConfig({ ...form })
    if (res.code === 200) {
      ElMessage.success(t('图片存储配置已保存'))
      loadData()
    } else {
      ElMessage.error(res.msg || t('保存失败'))
    }
  } finally {
    saving.value = false
  }
}

async function testConfig() {
  testing.value = true
  try {
    const res = await erpApi.testStorageConfig({ ...form })
    if (res.code === 200) ElMessage.success(res.msg || t('存储连接测试通过'))
    else ElMessage.error(res.msg || t('连接测试失败'))
  } finally {
    testing.value = false
  }
}

onMounted(loadData)
</script>
