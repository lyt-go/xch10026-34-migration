import { computed, onMounted, ref, watch, type Ref } from 'vue'

import {
  claimBorehole,
  createEntry,
  downloadEntries,
  fetchClaimQueue,
  fetchProjectCompletion,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  fetchCrossSummary,
  fetchCrossChain,
  type ClaimItem,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

export function useWorkbench(moduleKey: Ref<string>) {
  const meta = moduleMeta(moduleKey.value)
  const rows = ref<EntryRow[]>([])
  const total = ref(0)
  const errorMessage = ref('')
  const filters = ref<Record<string, string>>({})
  const filterFields = meta.fields.slice(0, 3)
  const showCreate = ref(false)
  const creating = ref(false)
  const createValues = ref<Record<string, string>>({})

  const showCrossFeatures = computed(() =>
    ['borehole_record', 'stratum_layer', 'soil_sample', 'lab_test',
     'in_situ_test', 'bearing_capacity', 'survey_report', 'project_register',
     'profile_section', 'parameter_stat', 'quality_check', 'data_archive']
     .includes(meta.key),
  )

  const crossSummary = ref<any>(null)
  const selectedRow = ref<EntryRow | null>(null)
  const rowCrossChain = ref<any>(null)

  // 待认领钻孔：迁移后同名多项目的存量，交接人员在页面上明确选择后认领。
  const claimQueue = ref<ClaimItem[]>([])
  const claimSelections = ref<Record<number, string>>({})

  // 项目结题范围预览：按项目编号取所属钻孔，排除待认领/只有名称的记录。
  const completionPreview = ref<any>(null)

  async function loadCompletionPreview() {
    if (meta.key !== 'project_register') {
      completionPreview.value = null
      return
    }
    try {
      const payload = await listEntries(meta.key, {})
      completionPreview.value = payload.items.length
        ? await fetchProjectCompletion(Number(payload.items[0].id))
        : null
    } catch {
      completionPreview.value = null
    }
  }

  async function loadClaimQueue() {
    if (meta.key !== 'borehole_record') {
      claimQueue.value = []
      return
    }
    try {
      const payload = await fetchClaimQueue()
      claimQueue.value = payload.items
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '待认领钻孔读取失败'
    }
  }

  async function submitClaim(item: ClaimItem) {
    const projectNumber = (claimSelections.value[item.id] || '').trim()
    if (!projectNumber) {
      errorMessage.value = '请先选择候选项目'
      return
    }
    errorMessage.value = ''
    try {
      const result = await claimBorehole(item.id, projectNumber, '交接人员')
      if (!result.ok) throw new Error(result.message)
      delete claimSelections.value[item.id]
      await reload()
      await loadClaimQueue()
      await loadCompletionPreview()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '认领失败'
    }
  }

  const stats = computed(() => [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
    {
      label: meta.metrics[2],
      value: rows.value.filter(
        (row) => row.status === (meta.statuses.includes('已确认')
          ? '已确认' : meta.statuses[meta.statuses.length - 1])
      ).length,
    },
  ])

  const statusSummary = computed(() =>
    meta.statuses.map((status) => ({
      status,
      count: rows.value.filter((row) => String(row.status) === status).length,
    })),
  )

  const boreholeProgress = computed(() => {
    if (meta.key !== 'borehole_record') return []
    return rows.value.map((row) => {
      const statusIdx = meta.statuses.indexOf(String(row.status))
      const pct = Math.max(statusIdx * 33, 10)
      const colors = ['#9ca3af', '#3b82f6', '#22c55e', '#8b5cf6']
      return {
        id: String(row['钻孔编号'] || ''),
        status: String(row.status || ''),
        depth: String(row['钻孔深度'] || ''),
        pct: Math.min(pct, 100),
        color: colors[statusIdx] || '#9ca3af',
      }
    })
  })

  const stratumVisualData = computed(() => {
    if (meta.key !== 'stratum_layer') return []
    const soilColors: Record<string, string> = {
      '填土': '#d4a574', '粉质粘土': '#c9a96e', '粘土': '#b8860b',
      '砂土': '#f4a460', '卵石': '#808080', '基岩': '#2f4f4f',
      '粉土': '#deb887', '淤泥': '#2e4057', '圆砾': '#a0a0a0',
    }
    return rows.value.map((row) => {
      const depth = parseFloat(String(row['层底深度'] || '0').replace('m', '')) || 10
      const soil = String(row['岩土名称'] || '')
      const color = soilColors[soil] || '#c9a96e'
      return { name: soil, depth: String(row['层底深度'] || ''), height: Math.max(depth * 6, 40), color }
    })
  })

  const testLinkageData = computed(() => {
    if (meta.key !== 'lab_test') return []
    return rows.value.map((row) => ({
      id: String(row['试验编号'] || ''),
      sampleId: String(row['样品编号'] || ''),
      project: String(row['试验项目'] || ''),
      result: String(row['试验结果'] || ''),
      status: String(row.status || ''),
      statusClass:
        String(row.status) === '已报告'
          ? 'done'
          : String(row.status) === '试验中'
            ? 'in-progress'
            : 'pending',
    }))
  })

  function statusBadge(status: string): string {
    const map: Record<string, string> = {
      '待立项': 'badge-pending', '已立项': 'badge-active', '勘察中': 'badge-progress', '已结题': 'badge-done',
      '待开孔': 'badge-pending', '钻进中': 'badge-progress', '已终孔': 'badge-active', '已封孔': 'badge-done',
      '已报告': 'badge-done', '已通过': 'badge-done', '已发布': 'badge-done',
      '已归档': 'badge-done', '已备份': 'badge-done',
    }
    return map[status] || ''
  }

  function resetFilters() {
    filters.value = {}
    void reload()
  }

  async function exportRows() {
    errorMessage.value = ''
    try {
      await downloadEntries(meta.key, filters.value)
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '导出失败'
    }
  }

  // 登记表单只填由用户申报的字段：认领状态、项目名称等由服务端按项目编号回填。
  const createFields = computed(() =>
    meta.key === 'borehole_record'
      ? ['钻孔编号', '所属项目', '项目编号', '钻孔深度', '孔口标高', '地下水水位', '钻探日期', '钻机型号', '备注说明']
      : meta.fields,
  )

  function openCreate() {
    createValues.value = Object.fromEntries(createFields.value.map((field) => [field, '']))
    errorMessage.value = ''
    showCreate.value = true
  }

  async function submitCreate() {
    creating.value = true
    errorMessage.value = ''
    try {
      const values = Object.fromEntries(
        Object.entries(createValues.value).filter(([, value]) => value !== ''),
      )
      const clientVersion = meta.key === 'borehole_record' ? 'workbench-3.0' : undefined
      const result = await createEntry(meta.key, values, clientVersion)
      if (!result.ok) throw new Error(result.message)
      showCreate.value = false
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '登记失败'
    } finally {
      creating.value = false
    }
  }

  async function runAction(action: string, row: EntryRow) {
    errorMessage.value = ''
    try {
      const result = await applyAction(meta.key, Number(row.id), action)
      if (!result.ok) throw new Error(result.message)
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '操作失败'
    }
  }

  async function loadCrossSummary() {
    errorMessage.value = ''
    try {
      crossSummary.value = await fetchCrossSummary(meta.key)
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '链路摘要加载失败'
    }
  }

  async function rowClick(row: EntryRow) {
    selectedRow.value = row
    errorMessage.value = ''
    try {
      rowCrossChain.value = await fetchCrossChain(meta.key, Number(row.id))
    } catch {
      rowCrossChain.value = null
    }
    if (meta.key === 'project_register') {
      try {
        completionPreview.value = await fetchProjectCompletion(Number(row.id))
      } catch {
        completionPreview.value = null
      }
    }
  }

  let requestNumber = 0
  async function reload() {
    const current = ++requestNumber
    errorMessage.value = ''
    try {
      const payload = await listEntries(meta.key, filters.value)
      if (current !== requestNumber) return
      rows.value = payload.items
      total.value = payload.total
    } catch (error) {
      if (current === requestNumber)
        errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
    }
  }

  onMounted(() => {
    void reload()
    void loadCrossSummary()
    void loadClaimQueue()
    void loadCompletionPreview()
  })
  watch(moduleKey, () => {
    void reload()
    void loadCrossSummary()
    void loadClaimQueue()
    void loadCompletionPreview()
  })

  return {
    meta,
    rows,
    total,
    errorMessage,
    filters,
    filterFields,
    createFields,
    showCreate,
    creating,
    createValues,
    showCrossFeatures,
    crossSummary,
    selectedRow,
    rowCrossChain,
    claimQueue,
    claimSelections,
    submitClaim,
    completionPreview,
    stats,
    statusSummary,
    boreholeProgress,
    stratumVisualData,
    testLinkageData,
    statusBadge,
    resetFilters,
    exportRows,
    openCreate,
    submitCreate,
    runAction,
    loadCrossSummary,
    rowClick,
    reload,
  }
}