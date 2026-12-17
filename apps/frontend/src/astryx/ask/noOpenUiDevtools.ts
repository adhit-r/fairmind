// @openuidev/react-lang mounts an inspect widget in development, loaded from a CDN, and it swallows Escape
// before a drawer can close. The library skips the mount when this flag is already set, so import this first.
(globalThis as Record<symbol, unknown>)[Symbol.for('openui.devtools.autoMount')] = true

export {}
