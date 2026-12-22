<template>
  <el-alert :closable="false" :title="t('保存后请在定时任务启用「店铺运营计划」。默认关闭，每 5 分钟检查到期店铺。')" />
  <el-form label-position="top" style="margin-top:16px">
    <el-form-item :label="t('自动执行')">
      <el-checkbox-group v-model="form.jobs">
        <el-checkbox v-for="(name,key) in jobs" :key="key" :value="key">{{ t(name) }}</el-checkbox>
      </el-checkbox-group>
    </el-form-item>
    <div class="merchant-grid">
      <div>
        <el-form-item :label="t('间隔（分钟）')"><el-input-number v-model="form.interval" :min="15" :max="10080" :precision="0"/></el-form-item>
        <el-form-item :label="t('回查天数')"><el-input-number v-model="form.days" :min="1" :max="31" :precision="0"/></el-form-item>
        <el-form-item :label="t('结算原币')"><el-select v-model="form.currency" style="max-width:210px">
          <el-option v-for="s in ['RUB','CNY','EUR','USD','KZT','BYN']" :key="s" :value="s" :label="s"/>
        </el-select></el-form-item>
      </div>
      <div>
        <el-form-item label="Ozon Performance · Client ID"><el-input v-model.trim="form.client" autocomplete="off"/></el-form-item>
        <el-form-item label="Client Secret"><el-input type="password" v-model="form.secret" autocomplete="new-password" :placeholder="form.hasSecret?t('留空不改'):''"/></el-form-item>
        <p class="merchant-help">{{ t('广告凭证独立保存。邮件使用服务端配置的 SMTP 账号与收件人，仅发送有变化的异常摘要。') }}</p>
      </div>
    </div>
    <el-form-item v-if="form.jobs.includes('email')" :label="t('邮件提醒')">
      <el-checkbox-group v-model="form.alerts"><el-checkbox v-for="(name,key) in alerts" :key="key" :value="key">{{ t(name) }}</el-checkbox></el-checkbox-group>
    </el-form-item>
    <el-button type="primary" :loading="busy" @click="save">{{ t('保存') }}</el-button>
    <el-button @click="$router.push('/jobs')">{{ t('定时任务') }}</el-button>
  </el-form>
  <h3>{{ t('执行记录') }}</h3>
  <p v-for="(record,key) in form.history" :key="key">{{ t(jobs[String(key)]) }} · {{ displayTime(record.at) }} · {{ record.error || record.task || record.count }}</p>
</template>
<script setup lang="ts">
import {ref} from 'vue'
import {t} from '@/i18n'
import {displayTime} from '@/composables/workbenchTime'
import {submit} from '@/api/merchant'
const props=defineProps<{shop:string;plan:any}>(),emit=defineEmits(['saved'])
const form=ref(JSON.parse(JSON.stringify(props.plan))),busy=ref(false)
const jobs:Record<string,string>={online:'商品和库存',sales:'销售统计',finance:'结算流水',returns:'退货',ads:'广告费',email:'邮件提醒'}
const alerts={stock:'低库存提醒',freight:'运费变化',margin:'利润预警',deadline:'发货提醒',failures:'后台任务异常'}
async function save(){
  busy.value=true
  const res=await submit('plan',{...form.value,storeId:props.shop})
  busy.value=false
  if(res)emit('saved')
}
</script>
