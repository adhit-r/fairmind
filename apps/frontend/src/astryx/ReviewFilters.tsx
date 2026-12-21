'use client'

import { useId } from 'react'
import './pages/review-filters.css'

interface ReviewFiltersProps {
  label: string
  value: string
  onChange: (value: string) => void
  options: { value: string; label: string; count?: number }[]
}

/** Keep every label and count visible as filters wrap, with native radio keyboard navigation. */
export function ReviewFilters({ label, value, onChange, options }: ReviewFiltersProps) {
  const name = useId()
  return (
    <div className="fm-review-filters" role="radiogroup" aria-label={label}>
      {options.map(option => (
        <label key={option.value}>
          <input type="radio" name={name} value={option.value} checked={value === option.value}
            onChange={() => onChange(option.value)} />
          {option.label}{option.count !== undefined && <span>{option.count}</span>}
        </label>
      ))}
    </div>
  )
}
