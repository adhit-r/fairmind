/**
 * Evidence API Hooks — V2
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { apiClient, type ApiResponse } from '../api-client'
import { API_ENDPOINTS } from '../endpoints'
import { GovernanceScopeMismatchError, requireResponseScope } from './useGovernanceAssurance'
import { withOrg } from './usePacks'

export interface Evidence {
  id: string
  systemId: string
  type: string
  /** The related release check, including measured runs mapped through a common control. */
  gateCheck?: string | null
  title: string
  source: string
  status: string
  uploadedBy: string
  capturedAt: string
  content: any
  confidence: number
  metadata: Record<string, any>
  tags: string[]
  folder: string
  artifactKind: string
  fileUrl: string
  fileName: string
  fileSize: number
  timestamp: string
  stale: boolean
  linkedEntityCount: number
  linkedEntities: EvidenceLink[]
  metadataSummary: Record<string, any>
  workflowState: string
}

export interface EvidenceLink {
  id: string
  entityType: string
  entityId: string
  createdAt: string
}

export interface CollectEvidenceInput {
  systemId: string
  type: string
  title?: string
  content: unknown
  confidence: number
  tags?: string[]
  folder?: string
  artifactKind?: string
  fileUrl?: string
  fileName?: string
  fileSize?: number
  uploadedBy?: string
}

export interface EvidenceUpdateInput {
  title?: string
  status?: string
  tags?: string[]
  folder?: string
  artifactKind?: string
  fileUrl?: string
  fileName?: string
  fileSize?: number
}

export interface EvidenceSummary {
  systemId: string
  totalEvidence: number
  linkedEvidence: number
  averageConfidence: number
  highConfidenceEvidence: number
  evidenceTypes: Array<{ type: string; count: number }>
  metadataSources: Array<{ source: string; count: number }>
  workflowState: string
  decisionReadiness: string
  missingSignals: string[]
  recommendedNextStep: string
}

const EMPTY_SUMMARY: EvidenceSummary = {
  systemId: '',
  totalEvidence: 0,
  linkedEvidence: 0,
  averageConfidence: 0,
  highConfidenceEvidence: 0,
  evidenceTypes: [],
  metadataSources: [],
  workflowState: 'empty',
  decisionReadiness: 'needs_evidence',
  missingSignals: [],
  recommendedNextStep: '',
}

function toSummary(returned: EvidenceSummary | null, targetSystemId: string): EvidenceSummary {
  return {
    ...EMPTY_SUMMARY,
    ...(returned || {}),
    systemId: returned?.systemId || targetSystemId,
    missingSignals: Array.isArray(returned?.missingSignals) ? returned.missingSignals : [],
    evidenceTypes: Array.isArray(returned?.evidenceTypes) ? returned.evidenceTypes : [],
    metadataSources: Array.isArray(returned?.metadataSources) ? returned.metadataSources : [],
  }
}

function sortEvidence(records: Evidence[]) {
  return [...records].sort((left, right) => {
    const leftTime = new Date(left.timestamp).getTime()
    const rightTime = new Date(right.timestamp).getTime()
    return rightTime - leftTime
  })
}

export function useEvidence(systemId?: string, orgId?: string) {
  const [data, setData] = useState<Evidence[]>([])
  const [summary, setSummary] = useState<EvidenceSummary>(EMPTY_SUMMARY)
  const [dataSystemId, setDataSystemId] = useState(systemId || '')
  const [loading, setLoading] = useState(true)
  const [collecting, setCollecting] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [summaryAvailable, setSummaryAvailable] = useState(false)
  const requestVersion = useRef(0)
  const scoped = useCallback((path: string) => orgId ? withOrg(path, orgId) : path, [orgId])

  const loadEvidence = useCallback(async (targetSystemId: string) => {
    const currentRequest = ++requestVersion.current

    setDataSystemId(targetSystemId)
    setData([])
    setSummary({ ...EMPTY_SUMMARY, systemId: targetSystemId })
    setSummaryAvailable(false)
    setLoading(true)
    setError(null)

    try {
      const [recordsResponse, summaryResponse] = await Promise.all([
        apiClient.get<Evidence[]>(scoped(API_ENDPOINTS.aiGovernance.evidenceV2(targetSystemId))),
        apiClient.get<EvidenceSummary>(scoped(API_ENDPOINTS.aiGovernance.evidenceSummary(targetSystemId))),
      ])

      if (currentRequest !== requestVersion.current) {
        return
      }

      if (recordsResponse.success && recordsResponse.data) {
        const records = recordsResponse.data.map((record) => requireResponseScope('evidence', record, { systemId: targetSystemId }))
        const returnedSummary = summaryResponse.success && summaryResponse.data
          ? requireResponseScope('evidence summary', summaryResponse.data, { systemId: targetSystemId })
          : null
        setData(sortEvidence(records))
        setSummary(toSummary(returnedSummary, targetSystemId))
        setSummaryAvailable(Array.isArray(returnedSummary?.missingSignals))
      } else {
        throw new Error(recordsResponse.error || 'Failed to fetch evidence')
      }
    } catch (err) {
      if (currentRequest !== requestVersion.current) {
        return
      }
      setError(err instanceof Error ? err : new Error('Unknown error'))
      setData([])
      setSummary({ ...EMPTY_SUMMARY, systemId: targetSystemId })
    } finally {
      if (currentRequest === requestVersion.current) {
        setLoading(false)
      }
    }
  }, [scoped])

  useEffect(() => {
    if (!systemId) {
      requestVersion.current += 1
      setDataSystemId('')
      setData([])
      setSummary(EMPTY_SUMMARY)
      setError(null)
      setLoading(false)
      return
    }
    void loadEvidence(systemId)
  }, [loadEvidence, systemId])

  const refreshEvidence = useCallback(() => {
    if (!systemId) {
      requestVersion.current += 1
      setDataSystemId('')
      setData([])
      setSummary(EMPTY_SUMMARY)
      setError(null)
      setLoading(false)
      return Promise.resolve()
    }
    return loadEvidence(systemId)
  }, [loadEvidence, systemId])

  // Link changes alter the server's gap list but not the records, so reload only the summary. A failed
  // reload reads as "summary unavailable" rather than leaving the old, now wrong, gaps on screen.
  const refreshSummary = useCallback(async () => {
    if (!systemId) return
    const version = requestVersion.current
    let next: EvidenceSummary | null = null
    let mismatch: GovernanceScopeMismatchError | null = null
    try {
      const response = await apiClient.get<EvidenceSummary>(scoped(API_ENDPOINTS.aiGovernance.evidenceSummary(systemId)))
      if (response.success && response.data) {
        next = requireResponseScope('evidence summary', response.data, { systemId })
      }
    } catch (reason) {
      // A network failure keeps the unavailable summary; a summary for another system is an error.
      if (reason instanceof GovernanceScopeMismatchError) mismatch = reason
    }
    if (version !== requestVersion.current) return
    setSummary(toSummary(next, systemId))
    setSummaryAvailable(Array.isArray(next?.missingSignals))
    if (mismatch) setError(mismatch)
  }, [systemId, scoped])

  const collectEvidence = useCallback(async (params: CollectEvidenceInput): Promise<Evidence> => {
    setCollecting(true)
    try {
      const response: ApiResponse<Evidence> = await apiClient.post(
        scoped(API_ENDPOINTS.aiGovernance.evidenceCollectV2),
        {
          system_id: params.systemId,
          type: params.type,
          title: params.title || '',
          content: params.content ?? {},
          confidence: params.confidence,
          tags: params.tags || [],
          folder: params.folder || '',
          artifact_kind: params.artifactKind || 'narrative',
          file_url: params.fileUrl || '',
          file_name: params.fileName || '',
          file_size: params.fileSize || 0,
          uploaded_by: params.uploadedBy || '',
        }
      )
      if (response.success && response.data) {
        const item = requireResponseScope('evidence', response.data, { systemId: params.systemId })
        setData((current) => sortEvidence([item, ...current.filter((e) => e.id !== item.id)]))
        void refreshEvidence()
        return item
      }
      throw new Error(response.error || 'Evidence collection failed')
    } catch (err) {
      // Thrown to the caller (the uploader shows it); `error` stays the load error only.
      throw err instanceof Error ? err : new Error('Evidence collection failed')
    } finally {
      setCollecting(false)
    }
  }, [refreshEvidence, scoped])

  const updateEvidence = useCallback(async (evidenceId: string, updates: EvidenceUpdateInput): Promise<Evidence> => {
    const response: ApiResponse<Evidence> = await apiClient.patch(
      scoped(API_ENDPOINTS.aiGovernance.evidenceItem(evidenceId)),
      {
        title: updates.title,
        status: updates.status,
        tags: updates.tags,
        folder: updates.folder,
        artifact_kind: updates.artifactKind,
        file_url: updates.fileUrl,
        file_name: updates.fileName,
        file_size: updates.fileSize,
      }
    )
    if (response.success && response.data) {
      const updated = requireResponseScope('evidence', response.data, systemId ? { id: evidenceId, systemId } : { id: evidenceId })
      setData((current) =>
        sortEvidence(current.map((e) => (e.id === evidenceId ? updated : e)))
      )
      return updated
    }
    throw new Error(response.error || 'Update failed')
  }, [systemId, scoped])

  const addLink = useCallback(async (evidenceId: string, entityType: string, entityId: string): Promise<EvidenceLink> => {
    const response: ApiResponse<EvidenceLink> = await apiClient.post(
      scoped(API_ENDPOINTS.aiGovernance.evidenceItemLinks(evidenceId)),
      { entity_type: entityType, entity_id: entityId }
    )
    if (response.success && response.data) {
      const link = requireResponseScope('evidence link', response.data, { entityType, entityId })
      setData((current) =>
        current.map((e) => {
          if (e.id !== evidenceId) return e
          const newLinks = [...e.linkedEntities, link]
          return { ...e, linkedEntities: newLinks, linkedEntityCount: newLinks.length, workflowState: 'linked' }
        })
      )
      void refreshSummary()
      return link
    }
    throw new Error(response.error || 'Failed to add link')
  }, [refreshSummary, scoped])

  const removeLink = useCallback(async (evidenceId: string, linkId: string): Promise<void> => {
    const response: ApiResponse<{ deleted: boolean }> = await apiClient.delete(
      scoped(API_ENDPOINTS.aiGovernance.evidenceItemLink(evidenceId, linkId))
    )
    if (response.success) {
      setData((current) =>
        current.map((e) => {
          if (e.id !== evidenceId) return e
          const newLinks = e.linkedEntities.filter((l) => l.id !== linkId)
          return { ...e, linkedEntities: newLinks, linkedEntityCount: newLinks.length, workflowState: newLinks.length > 0 ? 'linked' : 'collected' }
        })
      )
      void refreshSummary()
      return
    }
    throw new Error(response.error || 'Failed to remove link')
  }, [refreshSummary, scoped])

  const scopeMatches = dataSystemId === (systemId || '')

  return {
    data: scopeMatches ? data : [],
    summary: scopeMatches ? summary : { ...EMPTY_SUMMARY, systemId: systemId || '' },
    summaryAvailable: scopeMatches && summaryAvailable,
    // Until the effect starts the load for a new system the held state belongs to the previous one,
    // so a system whose load has not begun is loading, never empty.
    loading: loading || !scopeMatches,
    collecting,
    error: scopeMatches ? error : null,
    collectEvidence,
    updateEvidence,
    addLink,
    removeLink,
    refreshEvidence,
  }
}
