'use client'

import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import './pages/review-filters.css'

interface ReviewFiltersProps {
  label: string
  value: string
  onChange: (value: string) => void
  options: { value: string; label: string; count?: number }[]
}

/** Keep every label and count visible as filters wrap, with radio keyboard navigation. */
export function ReviewFilters({ label, value, onChange, options }: ReviewFiltersProps) {
  return (
    <RadioGroup className="fm-review-filters" aria-label={label} value={value} onValueChange={onChange}>
      {options.map(option => (
        <label key={option.value}>
          <RadioGroupItem value={option.value} aria-label={[option.label, option.count].join(' ').trim()} />
          {option.label}{option.count !== undefined && <span>{option.count}</span>}
        </label>
      ))}
    </RadioGroup>
  )
}
