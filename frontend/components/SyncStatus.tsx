'use client';

import React, { useEffect, useState } from 'react';
import api from '@/lib/api';

interface SyncStatusData {
  total_files: number;
  processed: number;
  failed: number;
  pending: number;
  processing: number;
  status: string;
}

export default function SyncStatus() {
  const [data, setData] = useState<SyncStatusData | null>(null);
  const [loading, setLoading] = useState(false);

  const fetchStatus = async () => {
    setLoading(true);
    try {
      const res = await api.get('/sharepoint/status/');
      setData(res.data);
    } catch (err) {
      console.error("Failed to fetch sync status", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 10000); // Poll every 10s
    return () => clearInterval(interval);
  }, []);

  if (!data) return <div className="text-xs text-gray-500">Loading status...</div>;

  return (
    <div className="p-4 bg-gray-50 rounded-lg border border-gray-200 mt-4 text-sm">
      <div className="flex justify-between items-center mb-2">
        <h3 className="font-semibold text-gray-700">Sync Status</h3>
        <button 
          onClick={fetchStatus} 
          className={`text-blue-600 hover:text-blue-800 transition-colors ${loading ? 'animate-spin' : ''}`}
          title="Refresh"
        >
          ↻
        </button>
      </div>
      
      <div className="space-y-1">
        <div className="flex justify-between">
          <span className="text-gray-600">Total Files:</span>
          <span className="font-medium">{data.total_files}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-gray-600">Processed:</span>
          <span className="font-medium text-green-600">{data.processed}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-gray-600">Pending:</span>
          <span className="font-medium text-orange-600">{data.pending}</span>
        </div>
         <div className="flex justify-between">
          <span className="text-gray-600">Failed:</span>
          <span className="font-medium text-red-600">{data.failed}</span>
        </div>
      </div>
    </div>
  );
}
