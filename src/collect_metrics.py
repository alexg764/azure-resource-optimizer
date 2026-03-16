"""
Azure Resource Metrics Collector
Collects CPU, memory, and network metrics from Azure VMs and stores them in SQLite
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from azure.identity import AzureCliCredential, ManagedIdentityCredential
from azure.mgmt.resource import ResourceManagementClient
from azure.mgmt.monitor import MonitorManagementClient
from azure.mgmt.compute import ComputeManagementClient
import json
'''
# Remove deprecation warnings from output:
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)
'''

# Loads in environment variables
load_dotenv()

class AzureMetricsCollector:
    def __init__(self):
        """Initialize Azure clients and database connection"""
        self.subscription_id = os.getenv('AZURE_SUBSCRIPTION_ID')
        
        if not self.subscription_id:
            raise ValueError("AZURE_SUBSCRIPTION_ID not found in .env file")
        
        # Use Azure CLI credentials
        self.credential = ManagedIdentityCredential() if os.getenv('RUNNING_IN_AZURE') else AzureCliCredential()
        
        # Initialize Azure clients
        self.resource_client = ResourceManagementClient(
            self.credential, 
            self.subscription_id
        )
        self.monitor_client = MonitorManagementClient(
            self.credential,
            self.subscription_id
        )
        self.compute_client = ComputeManagementClient(
            self.credential,
            self.subscription_id
        )
        
        # Initialize database
        # local: self.db_path = 'data/metrics.db'
        self.db_path = os.getenv('DB_PATH', 'data/metrics.db') # for containerized solution
        self.init_database()
        
        print(f"Connected to Azure subscription: {self.subscription_id[:8]}...")
        print(f"Database initialized at: {self.db_path}")
    def init_database(self):
        """Create database and tables if they don't exist"""
        os.makedirs('data', exist_ok=True)
        
        conn = sqlite3.connect(self.db_path)
        
        # Read and execute schema
        with open('schema.sql', 'r') as f:
            schema = f.read()
            conn.executescript(schema)
        
        conn.commit()
        conn.close()
    
    def get_vms_in_resource_group(self, resource_group_name='rg-resource-optimizer'):
        """Get all VMs in the specified resource group"""
        print(f"\nSearching for VMs in resource group: {resource_group_name}")
        
        vms = []
        vm_list = self.compute_client.virtual_machines.list(resource_group_name)
        
        for vm in vm_list:
            vm_info = {
                'resource_id': vm.id,
                'name': vm.name,
                'type': vm.type,
                'location': vm.location,
                'vm_size': vm.hardware_profile.vm_size,
                'tags': json.dumps(vm.tags) if vm.tags else '{}'
            }
            vms.append(vm_info)
            print(f"  Found VM: {vm.name} ({vm.hardware_profile.vm_size})")
        
        return vms
    def store_resources(self, resources):
        """Store resource information in database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        for resource in resources:
            cursor.execute('''
                INSERT OR REPLACE INTO resources 
                (resource_id, resource_name, resource_type, vm_size, location, tags)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                resource['resource_id'],
                resource['name'],
                resource['type'],
                resource.get('vm_size'),
                resource['location'],
                resource['tags']
            ))
        
        conn.commit()
        conn.close()
        print(f"✓ Stored {len(resources)} resources in database")

    def get_metric_data(self, resource_id, metric_name, timespan_hours=1):
        """
        Fetch a specific metric from Azure Monitor
        
        Args:
            resource_id: Full Azure resource ID
            metric_name: Name of the metric (e.g., 'Percentage CPU')
            timespan_hours: How many hours of data to fetch
        """
        end_time = datetime.utcnow()
        start_time = end_time - timedelta(hours=timespan_hours)
        
        # Format timespan for Azure API
        timespan = f"{start_time.isoformat()}Z/{end_time.isoformat()}Z"
        
        try:
            metrics_data = self.monitor_client.metrics.list(
                resource_id,
                timespan=timespan,
                interval='PT5M',  # 5-minute intervals
                metricnames=metric_name,
                aggregation='Average'
            )
            
            # Extract the actual values
            for item in metrics_data.value:
                for timeseries in item.timeseries:
                    for data in timeseries.data:
                        if data.average is not None:
                            return data.average
            
            return None
            
        except Exception as e:
            print(f"Warning: Could not fetch {metric_name}: {str(e)[:100]}")
            return None
        
    def collect_vm_metrics(self, vm_resource_id, vm_name):
        """Collect all available metrics for a VM"""
        print(f"\n Collecting metrics for: {vm_name}")
        
        metrics = {
            'timestamp': datetime.utcnow(),
            'cpu_percent': None,
            'memory_percent': None,
            'network_in_bytes': None,
            'network_out_bytes': None,
            'disk_read_bytes': None,
            'disk_write_bytes': None
        }
        
        # Collect each metric
        metric_mappings = {
            'cpu_percent': 'Percentage CPU',
            'network_in_bytes': 'Network In Total',
            'network_out_bytes': 'Network Out Total',
            'disk_read_bytes': 'Disk Read Bytes',
            'disk_write_bytes': 'Disk Write Bytes'
        }
        
        for metric_key, metric_name in metric_mappings.items():
            value = self.get_metric_data(vm_resource_id, metric_name, timespan_hours=1)
            metrics[metric_key] = value
            
            if value is not None:
                print(f"  ✓ {metric_name}: {value:.2f}")
            else:
                print(f"  - {metric_name}: No data available yet")
        
        # Note: Memory metrics require guest OS diagnostics extension
        # For now, we'll leave memory as None
        print(f"Memory metrics require VM diagnostics extension (not enabled)")
        
        return metrics
    
    def store_metrics(self, resource_id, metrics):
        """Store collected metrics in database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO resource_metrics 
            (resource_id, timestamp, cpu_percent, memory_percent, 
             network_in_bytes, network_out_bytes, disk_read_bytes, disk_write_bytes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            resource_id,
            metrics['timestamp'],
            metrics['cpu_percent'],
            metrics['memory_percent'],
            metrics['network_in_bytes'],
            metrics['network_out_bytes'],
            metrics['disk_read_bytes'],
            metrics['disk_write_bytes']
        ))
        
        conn.commit()
        conn.close()
    
    def run_collection(self):
        """Main collection process"""
        print("\n" + "="*60)
        print("Azure Resource Metrics Collection")
        print("="*60)
        
        # Get all VMs
        vms = self.get_vms_in_resource_group()
        
        if not vms:
            print("\nNo VMs found in resource group!")
            print("Make sure your VMs are running and in your resource group!")
            return
        
        # Store VM info
        self.store_resources(vms)
        
        # Collect metrics for each VM
        print("\n" + "-"*60)
        for vm in vms:
            metrics = self.collect_vm_metrics(vm['resource_id'], vm['name'])
            self.store_metrics(vm['resource_id'], metrics)
            print(f"Metrics stored in database")
        
        print("\n" + "="*60)
        print(f"Collection complete! Collected metrics for {len(vms)} VMs")
        print(f"Data stored in: {self.db_path}")
        print("="*60 + "\n")

def main():
    """Run the metrics collector"""
    try:
        collector = AzureMetricsCollector()
        collector.run_collection()
        
    except Exception as e:
        print(f"\nError: {str(e)}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
