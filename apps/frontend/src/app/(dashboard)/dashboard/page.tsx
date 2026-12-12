import '@/astryx/pages/home.css'
import { LiveBoard } from '@/astryx/LiveBoard'
import { PinnedBoards } from '@/astryx/ask/PinnedBoards'

export default function HomePage() {
  return (
    <div className="fm-home-page">
      <LiveBoard />
      <PinnedBoards />
    </div>
  )
}
