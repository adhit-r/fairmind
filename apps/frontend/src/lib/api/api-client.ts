/**
 * API Client - Base client for all API calls
 * Handles authentication, error handling, retry logic, and request/response interceptors
 */

import { z } from 'zod'

import { API_ENDPOINTS } from './endpoints'
import { SESSION_CLEARED_EVENT } from '../session-state'

export const ORGANIZATION_UNAVAILABLE = 'fairmind:organization-unavailable'

/** Set while the browser is signed in to the public read-only demo; cleared with the session. */
export const DEMO_FLAG = 'fm_demo'

export interface ApiResponse<T> {
  success: boolean
  data?: T
  message?: string
  error?: string
  apiError?: ApiError
}

export interface ApiError {
  message: string
  status: number
  type: 'network' | 'server' | 'client' | 'timeout' | 'cors' | 'unknown'
  canRetry: boolean
  code?: string
  detail?: string
  nextAction?: string
  /** Raw `detail.code` of an envelope no known parser accepted; untrusted, map only known values. */
  detailCode?: string
  /** A machine reason under the code, e.g. which input-scan rule rejected an upload. */
  reasonCode?: string
}

enum ApiErrorType {
  NETWORK_ERROR = 'NETWORK_ERROR',
  CORS_ERROR = 'CORS_ERROR',
  NOT_FOUND = 'NOT_FOUND',
  SERVER_ERROR = 'SERVER_ERROR',
  TIMEOUT = 'TIMEOUT',
  UNKNOWN = 'UNKNOWN',
}

// Simple in-memory cache
const apiCache = new Map<string, { data: any; timestamp: number; ttl: number }>()

const getCachedData = (key: string): any | null => {
  const cached = apiCache.get(key)
  if (cached && Date.now() - cached.timestamp < cached.ttl) {
    return cached.data
  }
  if (cached) {
    apiCache.delete(key)
  }
  return null
}

const setCachedData = (key: string, data: any, ttl: number = 5 * 60 * 1000) => {
  apiCache.set(key, { data, timestamp: Date.now(), ttl })
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

const classifyError = (error: any, response?: Response): ApiError => {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    return {
      message: 'No internet connection. Please check your network.',
      status: 0,
      type: 'network',
      canRetry: true,
    }
  }

  if (response) {
    if (response.status === 401 || response.status === 403) {
      return {
        message: 'Authentication failed',
        status: response.status,
        type: 'client',
        canRetry: false,
      }
    }

    if (response.status === 404) {
      return {
        message: 'Endpoint not found',
        status: 404,
        type: 'client',
        canRetry: false,
      }
    }

    if (response.status === 409) {
      return {
        message: 'The record changed while you were editing it',
        status: 409,
        type: 'client',
        canRetry: false,
      }
    }

    if (response.status >= 500) {
      return {
        message: 'Server error occurred',
        status: response.status,
        type: 'server',
        canRetry: true,
      }
    }

    if (response.status >= 400) {
      return {
        message: 'Request failed',
        status: response.status,
        type: 'client',
        canRetry: false,
      }
    }

    if (response.status === 0 || error?.message?.includes('CORS')) {
      return {
        message: 'Connection blocked. Check CORS configuration.',
        status: 0,
        type: 'cors',
        canRetry: false,
      }
    }
  }

  if (error?.name === 'AbortError' || error?.message?.includes('timeout')) {
    return {
      message: 'Request timed out',
      status: 0,
      type: 'timeout',
      canRetry: true,
    }
  }

  return {
    message: error?.message || 'Unknown error occurred',
    status: 0,
    type: 'unknown',
    canRetry: true,
  }
}

// A timed-out or 5xx create may already have committed, so only these replay safely.
const IDEMPOTENT_METHODS = new Set(['GET', 'HEAD', 'OPTIONS', 'PUT', 'DELETE'])

interface RequestOptions extends RequestInit {
  /** Retry timeouts, network and 5xx errors. Defaults to on for idempotent methods only; POST and PATCH must opt in. */
  enableRetry?: boolean
  refreshOnUnauthorized?: boolean
  maxRetries?: number
  retryDelay?: number
  timeout?: number
  cacheKey?: string
  useCache?: boolean
  /** Return the body as a Blob instead of parsing JSON (file downloads). */
  responseType?: 'blob'
}

type ErrorPayload = {
  detail?: unknown
  details?: unknown
  error?: unknown
  message?: unknown
}

/** First field error of a request validation failure ({loc, msg} list), as "email: value is not...". */
function validationMessage(payload: ErrorPayload): string | undefined {
  const list = Array.isArray(payload.details) ? payload.details : Array.isArray(payload.detail) ? payload.detail : []
  const first = list.find((item): item is { loc?: unknown; msg: string } => typeof item?.msg === 'string')
  if (!first) return undefined
  const field = Array.isArray(first.loc) ? first.loc.filter((p) => p !== 'body').join('.') : ''
  return field ? `${field}: ${first.msg}` : first.msg
}

const workflowErrorCodeSchema = z.enum([
  'executor_unavailable',
  'fairmind_worker_delivery_disabled',
  'plan_inactive',
  'plan_archived',
  'passport_link_conflict',
  'passport_scope_mismatch',
  'suite_mismatch',
  'target_kind_mismatch',
  'target_kind_unverifiable',
  'passport_snapshot_invalid',
  'evaluation_persistence_failed',
])

const evaluatorCatalogErrorCodeSchema = z.enum([
  'assurance_feature_disabled',
  'evaluation_catalog_admin_forbidden',
  'evaluator_registration_not_found',
  'evaluator_registration_transition_conflict',
  'evaluator_registration_transition_invalid',
  'evaluator_registration_four_eyes_required',
  'evaluator_registration_invalid',
  'evaluator_registration_request_invalid',
  'evaluator_registration_exists',
  'evaluator_registration_signing_authority_untrusted',
  'idempotency_conflict',
])

const workflowErrorEnvelopeSchema = z.strictObject({
  detail: z.strictObject({
    code: workflowErrorCodeSchema,
    message: z.string().min(1),
    nextAction: z.string().min(1),
  }),
})

const evaluatorCatalogErrorEnvelopeSchema = z.strictObject({
  detail: z.strictObject({
    code: evaluatorCatalogErrorCodeSchema,
    message: z.string().min(1),
  }),
})

function stringValue(value: unknown): string | undefined {
  return typeof value === 'string' && value.length > 0 ? value : undefined
}

function decodeFailure(
  payload: unknown,
  classified: ApiError,
): Pick<ApiResponse<never>, 'success' | 'error' | 'apiError'> {
  const payloadRecord = payload && typeof payload === 'object' && !Array.isArray(payload)
    ? payload as ErrorPayload
    : {}
  const parsedWorkflow = workflowErrorEnvelopeSchema.safeParse(payload)
  const workflowDetail = parsedWorkflow.success ? parsedWorkflow.data.detail : undefined
  const parsedEvaluatorCatalog = evaluatorCatalogErrorEnvelopeSchema.safeParse(payload)
  const evaluatorCatalogDetail = parsedEvaluatorCatalog.success ? parsedEvaluatorCatalog.data.detail : undefined
  const untrustedDetail = payloadRecord.detail && typeof payloadRecord.detail === 'object' && !Array.isArray(payloadRecord.detail)
    ? payloadRecord.detail as Record<string, unknown>
    : undefined
  const knownMessage = stringValue(workflowDetail?.message) || stringValue(evaluatorCatalogDetail?.message)
  const legacyDetail = stringValue(payloadRecord.detail)
  const untrustedMessage = stringValue(untrustedDetail?.message)
  const message = knownMessage
    || legacyDetail
    || untrustedMessage
    || validationMessage(payloadRecord)
    || stringValue(payloadRecord.error)
    || stringValue(payloadRecord.message)
    || classified.message

  return {
    success: false,
    error: message,
    apiError: {
      ...classified,
      message,
      detail: knownMessage || legacyDetail || untrustedMessage || message,
      ...(workflowDetail ? { code: workflowDetail.code, nextAction: workflowDetail.nextAction } : {}),
      ...(evaluatorCatalogDetail ? { code: evaluatorCatalogDetail.code } : {}),
      // Unparsed envelopes keep `code` undefined; the raw code goes in detailCode for callers that map only codes they know.
      ...(!workflowDetail && !evaluatorCatalogDetail && stringValue(untrustedDetail?.code) ? { detailCode: stringValue(untrustedDetail?.code) } : {}),
      ...(stringValue(untrustedDetail?.reasonCode) ? { reasonCode: stringValue(untrustedDetail?.reasonCode) } : {}),
    },
  }
}

export class ApiClient {
  private baseUrl: string
  private accessToken: string | null = null
  private refreshToken: string | null = null
  private refreshOrgId?: string
  private refreshPromise: { orgId?: string, promise: Promise<boolean> } | null = null
  private sessionEpoch = 0

  constructor(baseUrl?: string) {
    this.baseUrl = baseUrl || process.env.NEXT_PUBLIC_API_URL || '/api/proxy'
  }

  setAccessToken(token: string | null) {
    if (this.accessToken !== token) {
      this.refreshOrgId = undefined
      if (typeof window !== 'undefined') window.localStorage.removeItem('selected_org_id')
      this.sessionEpoch += 1
      this.refreshPromise = null
      this.clearCache()
    }
    this.accessToken = token
  }

  setRefreshToken(token: string | null) {
    if (this.refreshToken !== token) {
      this.sessionEpoch += 1
      this.refreshPromise = null
      this.clearCache()
    }
    this.refreshToken = token
  }

  hydrateSession() {
    if (typeof window === 'undefined') return

    const accessToken = window.localStorage.getItem('access_token')
    const refreshToken = window.localStorage.getItem('refresh_token')
    if (this.accessToken !== accessToken || this.refreshToken !== refreshToken) {
      this.refreshOrgId = undefined
      this.sessionEpoch += 1
      this.refreshPromise = null
      this.clearCache()
    }
    this.accessToken = accessToken
    this.refreshToken = refreshToken
  }

  clearCache() {
    apiCache.clear()
  }

  clearSession() {
    this.sessionEpoch += 1
    this.accessToken = null
    this.refreshOrgId = undefined
    this.refreshToken = null
    this.refreshPromise = null
    this.clearCache()
    if (typeof window !== 'undefined') {
      window.localStorage.removeItem('access_token')
      window.localStorage.removeItem('refresh_token')
      window.localStorage.removeItem('selected_org_id')
      window.localStorage.removeItem(DEMO_FLAG)
    }
  }

  /**
   * Swap the access token for a fresh one now. The organisation in a token is
   * fixed when it is issued, so call this after the caller joins one.
   */
  refreshSession(): Promise<boolean> {
    return this.refreshAccessToken()
  }

  /** Only the server's /organizations response confirms a session's scope. */
  async selectOrganization(orgId: string, activeOrgId?: string): Promise<boolean> {
    if (!this.refreshPromise) {
      // A newly invited user may still have an unscoped access token. Keep
      // the chosen membership for renewal so a retry won't use the default.
      this.refreshOrgId = activeOrgId || orgId
      if (!activeOrgId || orgId === activeOrgId) return true
    }
    return this.refreshAccessToken(orgId)
  }

  private async refreshAccessToken(orgId = this.refreshOrgId): Promise<boolean> {
    const refreshEpoch = this.sessionEpoch
    // A rotating refresh token can only be used once. Share an existing refresh
    // for this org, but wait for a different one before requesting a switch.
    while (this.refreshPromise) {
      const pending = this.refreshPromise
      if (pending.orgId === orgId) return pending.promise
      await pending.promise
      if (this.sessionEpoch !== refreshEpoch) return false
    }

    const pending = { orgId, promise: this.rotateAccessToken(orgId, refreshEpoch) }
    this.refreshPromise = pending
    try {
      return await pending.promise
    } finally {
      if (this.refreshPromise === pending) this.refreshPromise = null
    }
  }

  private async rotateAccessToken(orgId: string | undefined, refreshEpoch: number): Promise<boolean> {
    const refreshToken = this.refreshToken
    const switching = orgId !== this.refreshOrgId
    try {
      const response = await fetch(`${this.baseUrl}${API_ENDPOINTS.auth.refresh}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken || undefined, org_id: orgId }),
        credentials: 'include',
      })

      if (!response.ok) {
        if (this.sessionEpoch !== refreshEpoch) return false
        if (response.status === 401) {
          this.clearSession()
          if (typeof window !== 'undefined') window.dispatchEvent?.(new Event(SESSION_CLEARED_EVENT))
        } else if (response.status === 403 && orgId && !switching) {
          // The current membership ended. Prevent stale requests from replaying
          // in a different organisation. The account can still refresh on reload.
          this.sessionEpoch += 1
          this.clearCache()
          if (typeof window !== 'undefined') {
            if (window.localStorage.getItem('selected_org_id') === orgId) window.localStorage.removeItem('selected_org_id')
            window.dispatchEvent?.(new Event(ORGANIZATION_UNAVAILABLE))
          }
        }
        return false
      }

      const payload = await response.json()
      if (this.sessionEpoch !== refreshEpoch || this.refreshToken !== refreshToken) return false
      if (typeof payload.access_token !== 'string' || !payload.access_token) {
        if (!switching) this.clearSession()
        return false
      }

      if (switching) {
        // Old requests must not populate the cache or retry under a new org.
        this.sessionEpoch += 1
        this.clearCache()
        this.refreshOrgId = orgId
      }
      this.accessToken = payload.access_token
      if (typeof window !== 'undefined') {
        window.localStorage.setItem('access_token', payload.access_token)
      }
      // The HttpOnly cookie carries the rotated token. Older page-held sessions
      // keep its replacement in memory only.
      if (payload.refresh_token && this.refreshToken) {
        this.refreshToken = payload.refresh_token
        if (typeof window !== 'undefined') window.localStorage.removeItem('refresh_token')
      }
      return true
    } catch {
      if (this.sessionEpoch === refreshEpoch && !switching) this.clearSession()
      return false
    }
  }

  private async request<T>(
    endpoint: string,
    options: RequestOptions = {}
  ): Promise<ApiResponse<T>> {
    // Don't make requests during SSR
    if (typeof window === 'undefined') {
      return {
        success: false,
        error: 'API calls can only be made on the client side',
      }
    }

    const {
      enableRetry = IDEMPOTENT_METHODS.has((options.method ?? 'GET').toUpperCase()),
      refreshOnUnauthorized = true,
      maxRetries = 3,
      retryDelay = 1000,
      timeout = 10000,
      cacheKey,
      useCache = false,
      responseType,
      ...fetchOptions
    } = options
    const requestEpoch = this.sessionEpoch

    // Check cache first
    if (useCache && cacheKey) {
      const cached = getCachedData(cacheKey)
      if (cached) {
        return {
          success: true,
          data: cached as T,
        }
      }
    }

    // Scope is carried by the caller's explicit path or query contract. The
    // selected organization in local storage is a UI preference, never an API
    // authority, so it must not alter this request.
    const url = `${this.baseUrl}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`

    const headers: Record<string, string> = {
      // A FormData body sets its own multipart boundary; forcing JSON here drops the file.
      ...(fetchOptions.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(fetchOptions.headers as Record<string, string>),
    }

    if (this.accessToken) {
      headers['Authorization'] = `Bearer ${this.accessToken}`
    }

    let retryCount = 0
    const makeRequest = async (allowRefresh = refreshOnUnauthorized): Promise<ApiResponse<T>> => {
      if (this.sessionEpoch !== requestEpoch) {
        return {
          success: false,
          error: 'Session was cleared before the request completed',
          apiError: {
            message: 'Session was cleared before the request completed',
            status: 401,
            type: 'client',
            canRetry: false,
          },
        }
      }

      try {
        // Create abort controller for timeout
        const controller = new AbortController()
        const timeoutId = setTimeout(() => controller.abort(), timeout)

        const response = await fetch(url, {
          ...fetchOptions,
          headers,
          // Carries the HttpOnly refresh cookie both through the same-origin proxy
          // and to an API on another origin of the same site (local development).
          credentials: 'include',
          signal: controller.signal,
        })

        clearTimeout(timeoutId)

        if (this.sessionEpoch !== requestEpoch) {
          return {
            success: false,
            error: 'Session was cleared before the request completed',
            apiError: {
              message: 'Session was cleared before the request completed',
              status: 401,
              type: 'client',
              canRetry: false,
            },
          }
        }

        if (!response.ok) {
          if (response.status === 401 && allowRefresh) {
            const refreshed = await this.refreshAccessToken()
            if (refreshed) {
              headers['Authorization'] = `Bearer ${this.accessToken}`
              return makeRequest(false)
            }
          }

          const apiError = classifyError(null, response)

          // Retry logic for retryable errors
          if (enableRetry && apiError.canRetry && retryCount < maxRetries) {
            retryCount++
            const delay = retryDelay * Math.pow(2, retryCount - 1) // Exponential backoff
            await sleep(delay)
            return makeRequest()
          }

          const errorData = await response.json().catch(() => ({})) as unknown
          return decodeFailure(errorData, apiError) as ApiResponse<T>
        }

        // No body (204, or an empty 200): parsing it would throw, and the catch below would retry a DELETE that already succeeded.
        if (responseType !== 'blob' && (response.status === 204 || response.headers?.get?.('content-length') === '0')) return { success: true, data: undefined as T }

        const jsonData = responseType === 'blob' ? await response.blob() : await response.json()

        if (this.sessionEpoch !== requestEpoch) {
          return {
            success: false,
            error: 'Session was cleared before the request completed',
            apiError: {
              message: 'Session was cleared before the request completed',
              status: 401,
              type: 'client',
              canRetry: false,
            },
          }
        }

        if (responseType === 'blob') return { success: true, data: jsonData as T }

        // Cache successful response
        if (useCache && cacheKey) {
          setCachedData(cacheKey, jsonData)
        }

        // Handle different response formats
        // A JSON null body is a valid answer; reading .success on it would throw and the catch below would retry three times.
        if (jsonData?.success !== undefined) {
          // Already in ApiResponse format
          return jsonData as ApiResponse<T>
        } else {
          // Backend returns data directly, wrap it
          return {
            success: true,
            data: jsonData as T,
          }
        }
      } catch (error) {
        const apiError = classifyError(error)

        // Retry logic for retryable errors
        if (enableRetry && apiError.canRetry && retryCount < maxRetries) {
          retryCount++
          const delay = retryDelay * Math.pow(2, retryCount - 1) // Exponential backoff
          await sleep(delay)
          return makeRequest()
        }

        // Return error response instead of throwing
        if (error instanceof Error) {
          // Check if it's an abort error (timeout)
          if (error.name === 'AbortError') {
            return {
              success: false,
              error: 'Request timeout - please check your connection',
              apiError: {
                ...apiError,
                message: 'Request timeout - please check your connection',
                detail: 'Request timeout - please check your connection',
              },
            } as ApiResponse<T>
          }
          return {
            success: false,
            error: apiError.message || error.message || 'Network error occurred',
            apiError: {
              ...apiError,
              detail: apiError.message || error.message || 'Network error occurred',
            },
          } as ApiResponse<T>
        }
        return {
          success: false,
          error: apiError.message || 'Unknown error occurred',
          apiError: {
            ...apiError,
            detail: apiError.message || 'Unknown error occurred',
          },
        } as ApiResponse<T>
      }
    }

    return makeRequest()
  }

  /** While set, every GET path is added to it: how a board says which figures it reads. */
  recorder: Set<string> | null = null
  /** Set on the page of a shared view: GETs are answered from the sealed responses and never reach the network. */
  replay: Record<string, unknown> | null = null

  async get<T>(endpoint: string, options?: RequestOptions): Promise<ApiResponse<T>> {
    this.recorder?.add(endpoint)
    if (this.replay) {
      // Views sealed before the register read carried org_id hold it under the bare path.
      const data = (this.replay[endpoint] ?? this.replay[endpoint.split('?')[0]]) as T | undefined
      return data === undefined ? { success: false, error: 'This figure is not in the shared view' } : { success: true, data }
    }
    return this.request<T>(endpoint, { ...options, method: 'GET' })
  }

  async post<T>(endpoint: string, data?: any, options?: RequestOptions): Promise<ApiResponse<T>> {
    const isFormData = data instanceof FormData
    // A Blob (a picked File) goes as raw bytes; the caller's Content-Type names its type.
    const isRaw = typeof Blob !== 'undefined' && data instanceof Blob
    return this.request<T>(endpoint, {
      ...options,
      method: 'POST',
      body: isFormData || isRaw ? data : (data ? JSON.stringify(data) : undefined),
      headers: {
        ...options?.headers,
        ...(isFormData || isRaw ? {} : { 'Content-Type': 'application/json' }),
      }
    })
  }

  async put<T>(endpoint: string, data?: any, options?: RequestOptions): Promise<ApiResponse<T>> {
    return this.request<T>(endpoint, {
      ...options,
      method: 'PUT',
      body: data ? JSON.stringify(data) : undefined,
    })
  }

  async delete<T>(endpoint: string, options?: RequestOptions): Promise<ApiResponse<T>> {
    return this.request<T>(endpoint, { ...options, method: 'DELETE' })
  }

  async patch<T>(endpoint: string, data?: any, options?: RequestOptions): Promise<ApiResponse<T>> {
    return this.request<T>(endpoint, {
      ...options,
      method: 'PATCH',
      body: data ? JSON.stringify(data) : undefined,
    })
  }
}

export const apiClient = new ApiClient()

// Initialize from localStorage if available
if (typeof window !== 'undefined') {
  apiClient.hydrateSession()
}
