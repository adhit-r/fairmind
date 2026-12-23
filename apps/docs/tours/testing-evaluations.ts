import { role, tour } from '../capture/tour'

export default tour({
  page: 'app/testing/evaluations',
  title: 'Trace a fairness result to its evidence',
  steps: [
    { goto: '/evaluations', say: 'Start with all systems to compare results. Choose one system to see which checks are ready and what the others need.' },
    { point: role('radio', 'Installed'), say: 'Use Installed to show checks from packs your organisation has installed.' },
    { click: role('radio', 'Derived'), say: 'Derived checks read evidence already on file. To change a result, record a new measurement at its source.' },
    { click: role('button', /Selection-rate parity/i), say: 'Open selection-rate parity to see how the check compares groups and what threshold it uses.' },
    { point: role('heading', 'Results by system'), say: 'For each system with a result, follow its dated evidence link to the original fairness test.' },
  ],
})
