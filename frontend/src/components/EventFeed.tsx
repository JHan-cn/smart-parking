import type { LiveEvent } from '../api/types';
import { fmtTime } from '../utils/format';

export function EventFeed({ events, empty = '暂无事件' }: { events: LiveEvent[]; empty?: string }) {
  if (!events.length) return <div className="empty">{empty}</div>;
  return (
    <div className="feed">
      {events.map((event, index) => (
        <div className="feed-item" key={event.id ?? `${event.created_at}-${index}`}>
          <span className={`feed-dot ${event.level}`} />
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="feed-title">{event.title}</div>
            <div className="feed-msg">{event.message}</div>
          </div>
          <span className="feed-time">{fmtTime(event.created_at)}</span>
        </div>
      ))}
    </div>
  );
}
