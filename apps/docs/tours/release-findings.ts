import { role, text, tour } from '../capture/tour'

export default tour({
  page: 'app/release/findings',
  title: 'See where findings collect',
  steps: [
    { goto: '/findings', say: 'This page shows up to 50 findings across systems, most serious first. Open a system file to see its full list.' },
    { point: text('No findings'), say: 'This demo has no findings. A failed check, sustained drift or a manual assessment can raise one.' },
    { point: role('link', 'Testing'), say: 'Open Findings under Testing. For a closed finding, check whether the team completed tasks, recorded a mitigation, accepted risk or passed a qualifying retest.' },
  ],
})
