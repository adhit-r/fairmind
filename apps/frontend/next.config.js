/** @type {import('next').NextConfig} */
// Sent on every page and proxied API response. Cloudflare can add the same at
// the edge (deploy/lightsail/cloudflare.md); setting them here keeps them when
// the app runs anywhere else. A full CSP with nonces is a separate change.
const SECURITY_HEADERS = [
  { key: 'Strict-Transport-Security', value: 'max-age=31536000; includeSubDomains' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'X-Frame-Options', value: 'DENY' },
  // The directives that need no nonce: no plugins, no <base> hijack, forms post
  // only here, never framed. script-src with nonces needs every page rendered
  // per request and a production-build check, so it is a separate change.
  { key: 'Content-Security-Policy', value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'" },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'geolocation=(), microphone=(), camera=()' },
]

const nextConfig = {
  poweredByHeader: false,

  async headers() {
    return [
      { source: '/:path*', headers: SECURITY_HEADERS },
      // Authenticated API answers must never sit in a shared cache.
      { source: '/api/:path*', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
    ]
  },

  async redirects() {
    return [
      {
        source: '/audit-reports',
        destination: '/reports/system?view=assurance',
        permanent: false,
      },
      { source: '/compliance/dashboard', destination: '/frameworks', permanent: false },
      // Pages retired on 17 Dec 2026; their features moved into these pages.
      { source: '/compliance-dashboard', destination: '/frameworks', permanent: false },
      { source: '/ai-governance', destination: '/frameworks', permanent: false },
      { source: '/tests', destination: '/runs?tab=evaluations', permanent: false },
      { source: '/admin/users', destination: '/settings?section=platform-users', permanent: false },
      { source: '/admin/audit-log', destination: '/settings?section=audit-log', permanent: false },
      // Retired on 18 Dec 2026: packs moved to a Frameworks tab, workflows to a Runs tab. The system scope query carries over.
      { source: '/compliance', has: [{ type: 'query', key: 'view', value: 'packs' }], destination: '/frameworks?tab=packs', permanent: false },
      { source: '/compliance', has: [{ type: 'query', key: 'view', value: 'workflows' }], destination: '/runs?tab=workflows', permanent: false },
      { source: '/compliance', has: [{ type: 'query', key: 'view', value: 'add' }], destination: '/frameworks#fx-all', permanent: false },
      { source: '/compliance', destination: '/frameworks', permanent: false },
      // Older addresses for pages that now live in the new menu.
      { source: '/integrations', destination: '/discovery', permanent: false },
      { source: '/model-inventory', destination: '/systems', permanent: false },
      { source: '/risks', destination: '/findings', permanent: false },
      { source: '/remediation', destination: '/findings', permanent: false },
      { source: '/compliance/runs', destination: '/runs', permanent: false },
      { source: '/compliance/evaluations', destination: '/evaluations', permanent: false },
      { source: '/evidence/packs', destination: '/audits', permanent: false },
      // Pages folded into another page: the old address opens the same content in its new place.
      { source: '/auditor-packs', destination: '/audits', permanent: false },
      { source: '/internal-audit', destination: '/audits?tab=internal', permanent: false },
      { source: '/agent-audits', destination: '/evaluations?category=agent-audits', permanent: false },
      { source: '/environment', destination: '/evaluations?category=environment', permanent: false },
      { source: '/tasks', has: [{ type: 'query', key: 'task' }], destination: '/plan', permanent: false },
      { source: '/tasks', destination: '/needs-you?type=task', permanent: false },
      // The old org admin pages: people, roles and the audit log live in Settings now.
      { source: '/org-admin', destination: '/settings?section=team', permanent: false },
      { source: '/org-admin/members', destination: '/settings?section=team', permanent: false },
      { source: '/org-admin/roles', destination: '/settings?section=team', permanent: false },
      { source: '/org-admin/audit-log', destination: '/settings?section=audit-log', permanent: false },
      { source: '/org-admin/settings', destination: '/settings', permanent: false },
      { source: '/admin/roles', destination: '/settings?section=team', permanent: false },
      { source: '/remediation-wizard', destination: '/findings', permanent: false },
      // Retired tool pages: the evaluations they stood for live in the catalogue now.
      ...['/bias', '/advanced-bias', '/llm-judge', '/llm-testing', '/benchmarks', '/fairness-documentation', '/explainability-studio', '/multimodal-bias'].map(
        (source) => ({ source, destination: '/evaluations', permanent: false }),
      ),
      { source: '/ai-bom', destination: '/systems', permanent: false },
      { source: '/provenance', destination: '/systems', permanent: false },
    ]
  },

  // Performance optimizations
  compress: true,
  
  // Image optimization
  images: {
    formats: ['image/avif', 'image/webp'],
    deviceSizes: [640, 750, 828, 1080, 1200, 1920, 2048, 3840],
    imageSizes: [16, 32, 48, 64, 96, 128, 256, 384],
  },

  // Experimental features for better performance
  experimental: {
    optimizePackageImports: ['@tabler/icons-react', 'recharts'],
  },

  // Turbopack configuration (Next.js 16 default bundler)
  turbopack: {
    // jspdf's package.json resolves the `node` export condition during SSR
    // analysis, which loads `jspdf.node.min.js` and pulls in fflate's node
    // worker code that Turbopack cannot statically resolve. Force the browser
    // ES bundle for both client and server passes — jspdf is only ever
    // invoked from `'use client'` event handlers (e.g. reports/components/AssuranceReportStudio.tsx),
    // so the SSR pre-pass never actually executes the code.
    resolveAlias: {
      jspdf: 'jspdf/dist/jspdf.es.min.js',
    },
  },

  // Webpack optimizations (kept for compatibility but Turbopack is preferred)
  webpack: (config, { isServer }) => {
    if (!isServer) {
      // Tree shaking optimizations (removed usedExports due to conflict with cacheUnaffected)
      config.optimization = {
        ...config.optimization,
        sideEffects: false,
      }
    }
    return config
  },

  // Production optimizations
  productionBrowserSourceMaps: false,
  
  // Output configuration
  output: 'standalone',
}

const { withAstryx } = require('@astryxdesign/build/next')

module.exports = withAstryx(nextConfig)
