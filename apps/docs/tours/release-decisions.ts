import { css, role, tour } from '../capture/tour'

export default tour({
  page: 'app/release/decisions',
  title: 'Read a release decision and its sealed record',
  steps: [
    { goto: '/decisions', say: 'Decisions lists every release approval request for your systems.' },
    { point: role('radio', /^Pending/), say: 'The filters count systems awaiting their first request and requests that are pending, approved or rejected.' },
    { click: css('button.fm-dec-row', 0), say: 'Click a request to open it.' },
    { point: role('link', 'Open the system file'), say: 'The drawer shows the selected request. Reviewers can open the system file to check the release gate and decide.' },
  ],
})
