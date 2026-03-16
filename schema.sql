-- Resources table: stores info about each Azure resource
CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY,
    resource_name TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    vm_size TEXT,
    location TEXT,
    tags TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Metrics table: stores time-series metrics data
CREATE TABLE IF NOT EXISTS resource_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id TEXT NOT NULL,
    timestamp DATETIME NOT NULL,
    cpu_percent REAL,
    memory_percent REAL,
    network_in_bytes REAL,
    network_out_bytes REAL,
    disk_read_bytes REAL,
    disk_write_bytes REAL,
    FOREIGN KEY (resource_id) REFERENCES resources(resource_id)
);

-- Index for faster queries by timestamp
CREATE INDEX IF NOT EXISTS idx_metrics_timestamp ON resource_metrics(timestamp);
CREATE INDEX IF NOT EXISTS idx_metrics_resource ON resource_metrics(resource_id);