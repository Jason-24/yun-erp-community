<template>
  <div class="erp-page erp-page--scroll" v-loading="loading">
    <div class="settings-shell">
      <header class="erp-heading">
        <div class="page-head-title">
          <h1>{{ t('数据库设置') }}</h1>
        </div>
        <el-tag type="success" size="small" effect="light">{{ t('SQLite WAL 运行中') }}</el-tag>
      </header>

      <div class="erp-card">
        <p class="head-sub" style="margin: 0 0 14px">
          {{ t('当前运行引擎：') }}<strong>{{ form.activeType.toUpperCase() }}</strong>{{ t('（支持预配置与只读测试 MySQL 目标库连接）') }}
        </p>

        <el-form :model="form" :label-position="compactList ? 'top' : 'right'" label-width="115px" size="small">
          <el-form-item :label="t('目标数据库')">
            <el-radio-group v-model="form.targetType">
              <el-radio-button value="sqlite">{{ t('SQLite（本地默认）') }}</el-radio-button>
              <el-radio-button value="mysql">{{ t('MySQL（外部目标库）') }}</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <template v-if="form.targetType === 'mysql'">
            <el-row :gutter="12">
              <el-col :xs="24" :sm="16">
                <el-form-item :label="t('主机地址')"><el-input v-model="form.host" placeholder="127.0.0.1" /></el-form-item>
              </el-col>
              <el-col :xs="24" :sm="8">
                <el-form-item :label="t('端口')"><el-input-number v-model="form.port" :min="1" :max="65535" style="width: 100%" /></el-form-item>
              </el-col>
            </el-row>
            <el-form-item :label="t('数据库名')"><el-input v-model="form.database" /></el-form-item>
            <el-form-item :label="t('用户名')"><el-input v-model="form.username" /></el-form-item>
            <el-form-item :label="t('密码')">
              <el-input v-model="form.password" type="password" show-password :placeholder="t('留空表示保留已加密保存的密码')" />
            </el-form-item>
            <el-form-item :label="t('启用 TLS')"><el-switch v-model="form.tls" /></el-form-item>
          </template>

          <el-form-item>
            <el-button type="primary" :loading="saving" @click="save">{{ t('保存配置') }}</el-button>
            <el-button v-if="form.targetType === 'mysql'" :loading="testing" @click="testConn">{{ t('测试连接') }}</el-button>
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

defineOptions({ name: 'DatabaseSettings' })

const { compactList } = useProductListLayout()

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)

const form = reactive({
  activeType: 'sqlite',
  targetType: 'sqlite',
  host: '127.0.0.1',
  port: 3306,
  database: '',
  username: '',
  password: '',
  tls: false,
})

async function loadData() {
  loading.value = true
  try {
    const res = await erpApi.getDatabaseConfig()
    if (res.code === 200 && res.data) {
      Object.assign(form, { ...res.data, password: '' })
    }
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const res = await erpApi.updateDatabaseConfig({ ...form })
    if (res.code === 200) {
      ElMessage.success(t('数据库配置已保存'))
      loadData()
    } else {
      ElMessage.error(res.msg || t('保存失败'))
    }
  } finally {
    saving.value = false
  }
}

async function testConn() {
  testing.value = true
  try {
    const res = await erpApi.testDatabaseConfig({ ...form })
    if (res.code === 200 && res.data?.ok) ElMessage.success(res.data.message || t('连接测试成功'))
    else ElMessage.error(res.data?.message || res.msg || t('连接失败'))
  } finally {
    testing.value = false
  }
}

onMounted(loadData)
</script>
