'use client';

import React, { createContext, useCallback, useContext, useEffect, useRef, useState, ReactNode } from 'react';
import { apiClient, ORGANIZATION_UNAVAILABLE } from '@/lib/api/api-client';
import { Button } from '@/components/ui/button';

/**
 * Organization type structure
 * Represents a company/entity with users and resources
 */
export interface Organization {
  id: string;
  name: string;
  slug: string;
  domain?: string;
  owner_id: string;
  created_at: string;
  role: string; // "admin", "analyst", "viewer"
  permissions: string[];
}

/**
 * Context type definition for organization management
 */
export interface OrgContextType {
  organizations: Organization[];
  selectedOrg: Organization | null;
  isLoading: boolean;
  error: string | null;
  selectOrg: (orgId: string) => void;
  refreshOrgs: () => Promise<void>;
}

/**
 * Create the context
 */
const OrgContext = createContext<OrgContextType | undefined>(undefined);

/**
 * Organization Provider Component
 *
 * Wraps the application to provide organization context to all children.
 * Handles fetching user's organizations and managing org selection.
 *
 * Usage:
 * ```tsx
 * <OrgProvider>
 *   <YourApp />
 * </OrgProvider>
 * ```
 */
export function OrgProvider({ children }: { children: ReactNode }) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selectedOrg, setSelectedOrg] = useState<Organization | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [membershipLost, setMembershipLost] = useState(false);
  const [failedChoice, setFailedChoice] = useState<string | null>(null);
  const request = useRef(0);
  const busy = useRef(true);

  const loadOrgs = useCallback(async (switchTo?: string, useCurrent = false) => {
    const revision = ++request.current;
    let choice = switchTo;
    try {
      const res = await apiClient.get<{ organizations: Organization[]; active_org_id?: string }>('/api/v1/organizations');
      if (revision !== request.current) return;
      if (!res.success || !Array.isArray(res.data?.organizations)) {
        throw new Error(res.error || 'Failed to fetch organizations');
      }

      const { organizations, active_org_id: activeId } = res.data;
      setOrganizations(organizations);
      const savedId = useCurrent ? null : localStorage.getItem('selected_org_id');
      const org = organizations.find(o => o.id === (switchTo ?? savedId))
        ?? organizations.find(o => o.id === activeId)
        ?? organizations[0];

      if (switchTo && org?.id !== switchTo) {
        throw new Error('This organisation is no longer available.');
      }
      if (org) {
        // A saved choice is a preference. Confirm it with the server before
        // exposing an organisation to scoped reads and writes.
        if (activeId && activeId !== org.id) choice = org.id;
        const ready = await apiClient.selectOrganization(org.id, activeId);
        if (revision !== request.current) return;
        if (!ready) throw new Error(`Could not switch to ${org.name}. Check your access and try again.`);
        localStorage.setItem('selected_org_id', org.id);
        if (switchTo) {
          window.location.reload();
          return;
        }
        setSelectedOrg(org);
      } else {
        localStorage.removeItem('selected_org_id');
      }
    } catch (err) {
      if (revision !== request.current) return;
      setFailedChoice(choice ?? null);
      setError(err instanceof Error ? err.message : 'Failed to fetch organizations');
    }
    busy.current = false;
    setIsLoading(false);
  }, []);

  useEffect(() => {
    const onMembershipLost = () => {
      request.current += 1;
      setMembershipLost(true);
    };
    window.addEventListener(ORGANIZATION_UNAVAILABLE, onMembershipLost);
    // Start only after mount commits, including React's development remount.
    const revision = request.current;
    queueMicrotask(() => {
      if (revision === request.current) void loadOrgs();
    });
    return () => {
      window.removeEventListener(ORGANIZATION_UNAVAILABLE, onMembershipLost);
      request.current += 1;
      busy.current = true;
    };
  }, [loadOrgs]);

  const reloadOrgs = async (switchTo?: string, useCurrent = false) => {
    if (busy.current) return;
    busy.current = true;
    setIsLoading(true);
    setSelectedOrg(null);
    setFailedChoice(null);
    setError(null);
    return loadOrgs(switchTo, useCurrent);
  };
  const selectOrg = (orgId: string) => {
    if (orgId !== selectedOrg?.id && organizations.some(o => o.id === orgId)) void reloadOrgs(orgId);
  };
  const refreshOrgs = () => reloadOrgs();

  // Keep consumers mounted while loading, with selectedOrg null. Their scoped
  // reads start once on selection, even when React replays mount effects.
  if (membershipLost) {
    return (
      <div role="alert" className="grid justify-items-start gap-3 p-6">
        <p>Your current organisation is no longer available. Reload to check your remaining memberships.</p>
        <Button type="button" onClick={() => window.location.reload()}>Reload organisations</Button>
      </div>
    );
  }
  if (failedChoice) {
    return (
      <div role="alert" className="p-6">
        <p>{error}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button type="button" onClick={() => void reloadOrgs(failedChoice)}>Try again</Button>
          <Button type="button" variant="outline" onClick={() => void reloadOrgs(undefined, true)}>Use current organisation</Button>
        </div>
      </div>
    );
  }

  const value: OrgContextType = {
    organizations,
    selectedOrg,
    isLoading,
    error,
    selectOrg,
    refreshOrgs,
  };

  return <OrgContext.Provider value={value}>{children}</OrgContext.Provider>;
}

/** The organisation of a shared view: fixed, with no sign-in and nothing to switch. */
export function OrgSnapshotProvider({ orgId, children }: { orgId: string; children: ReactNode }) {
  const org: Organization = { id: orgId, name: 'Shared view', slug: '', owner_id: '', created_at: '', role: 'viewer', permissions: [] };
  const value: OrgContextType = { organizations: [org], selectedOrg: org, isLoading: false, error: null, selectOrg: () => {}, refreshOrgs: async () => {} };
  return <OrgContext.Provider value={value}>{children}</OrgContext.Provider>;
}

/**
 * Hook to use organization context
 *
 * Usage:
 * ```tsx
 * const { organizations, selectedOrg, selectOrg } = useOrg();
 * ```
 *
 * @throws Error if used outside OrgProvider
 */
export function useOrg(): OrgContextType {
  const context = useContext(OrgContext);

  if (!context) {
    throw new Error('useOrg must be used within an OrgProvider');
  }

  return context;
}
