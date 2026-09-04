package controller

import "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/buffer"

// shouldUseWriteBuffer keeps routing policy configuration-driven. Empty,
// disabled and threshold-sized requests stay on the synchronous direct path.
func shouldUseWriteBuffer(mgr *buffer.WriteBufferManager, rows int) bool {
	return rows > 0 && mgr != nil && mgr.IsEnabled() && rows < mgr.DirectFlushThreshold()
}
