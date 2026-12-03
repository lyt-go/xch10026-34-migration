import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
  clientVersion?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(clientVersion ? { 'X-Client-Version': clientVersion } : {}),
    },
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---- 跨模块增强 API ----

export async function fetchCrossChain(module: string, entryId: number): Promise<any> {
  const response = await request(`/api/cross/chain/${module}/${entryId}`)
  if (!response.ok) throw new Error('链路追溯失败')
  return await response.json()
}

export async function fetchCrossSummary(module: string, entryId?: number): Promise<any> {
  const query = entryId ? `?entry_id=${entryId}` : ''
  const response = await request(`/api/cross/summary/${module}${query}`)
  if (!response.ok) throw new Error('链路摘要失败')
  return await response.json()
}

export async function fetchBoreholeChain(boreholeId: string): Promise<any> {
  const response = await request(`/api/borehole/${boreholeId}/chain`)
  if (!response.ok) throw new Error('钻孔链路查询失败')
  return await response.json()
}

export async function fetchReportCompleteness(reportId: number): Promise<any> {
  const response = await request(`/api/report/${reportId}/completeness`)
  if (!response.ok) throw new Error('报告完备度查询失败')
  return await response.json()
}

export async function fetchEquipmentReadiness(): Promise<any> {
  const response = await request('/api/equipment/readiness')
  if (!response.ok) throw new Error('设备就绪查询失败')
  return await response.json()
}

export async function fetchQualityAudit(): Promise<any> {
  const response = await request('/api/quality/audit')
  if (!response.ok) throw new Error('质量审计失败')
  return await response.json()
}

// ---- 钻孔项目引用迁移 / 待认领 ----

export type ClaimCandidate = {
  id: number
  项目编号: string
  项目名称: string
  工程地点: string
  勘察阶段: string
  建设单位: string
  项目负责人: string
  status: string
}

export type ClaimItem = {
  id: number
  钻孔编号: string
  登记状态: string
  原申报内容: Record<string, string>
  待认领原因: string
  候选项目: ClaimCandidate[]
  候选项目编号: string[]
}

export async function fetchClaimQueue(): Promise<{ items: ClaimItem[]; total: number }> {
  const response = await request('/api/borehole-claims')
  if (!response.ok) throw new Error('待认领钻孔读取失败')
  return await response.json()
}

export async function claimBorehole(
  entryId: number,
  projectNumber: string,
  operator: string,
): Promise<ActionResult> {
  const response = await request(`/api/borehole-claims/${entryId}`, {
    method: 'POST',
    body: JSON.stringify({ project_number: projectNumber, operator }),
  })
  return await response.json()
}

export async function fetchProjectCompletion(projectId: number): Promise<any> {
  const response = await request(`/api/projects/${projectId}/completion`)
  if (!response.ok) throw new Error('结题范围核对失败')
  return await response.json()
}

export async function reviewProjectArchive(
  projectId: number,
  projectNumber: string,
  archive: boolean,
): Promise<ActionResult & { entry?: any }> {
  const response = await request(`/api/projects/${projectId}/archive-review`, {
    method: 'POST',
    body: JSON.stringify({
      project_number: projectNumber,
      action: archive ? '结题归档' : undefined,
    }),
  })
  return await response.json()
}