"use client";

import React, { useState, useEffect } from 'react';
import api from '../lib/api';
import { FileText, Database, ChevronRight, ChevronLeft, Loader2, Folder, ArrowLeft, Search, RefreshCw } from 'lucide-react';
import { clsx } from 'clsx';
import { twMerge } from 'tailwind-merge';

export interface FileItem {
  name: string;
  id: string;
  webUrl: string;
  type?: 'file' | 'folder';
  downloadUrl?: string; // Optional
}

interface SidebarProps {
  onFileSelect: (items: FileItem[]) => void;
  isOpen: boolean;
  toggleSidebar: () => void;
}

export default function Sidebar({ onFileSelect, isOpen, toggleSidebar }: SidebarProps) {
  const [files, setFiles] = useState<FileItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  // Store full objects
  const [selectedItems, setSelectedItems] = useState<FileItem[]>([]);
  
  // Navigation State
  const [currentFolderId, setCurrentFolderId] = useState<string | null>(null);
  const [folderHistory, setFolderHistory] = useState<{id: string | null, name: string}[]>([]);

  const fetchFiles = async (folderId: string | null = currentFolderId, syncType: 'none' | 'incremental' | 'full' = 'none') => {
    setLoading(true);
    try {
      let url = '/sharepoint/files';
      const params = new URLSearchParams();
      
      if (syncType === 'full') params.append('force_sync', 'true');
      if (syncType === 'incremental') params.append('sync', 'true');
      
      if (searchQuery) {
          params.append('search', searchQuery);
      } else if (folderId) {
          params.append('folder_id', folderId);
      }
      
      const queryString = params.toString();
      if (queryString) url += `?${queryString}`;

      const res = await api.get(url);
      setFiles(res.data.files || []);
    } catch (error) {
      console.error("Failed to fetch files", error);
    } finally {
      setLoading(false);
    }
  };

  // Debounce search
  useEffect(() => {
      const timer = setTimeout(() => {
          fetchFiles(currentFolderId);
      }, 500);
      return () => clearTimeout(timer);
  }, [searchQuery]); // Note: currentFolderId dependency omitted to avoid double fetch on click, 
                     // but strictly it should be there. 
                     // However, if we change folder, we explicitly call fetchFiles.
                     // The debounced effect is primarily for search.


  const handleFolderClick = (folder: FileItem) => {
      setFolderHistory([...folderHistory, { id: currentFolderId, name: folder.name }]); 
      setCurrentFolderId(folder.id);
      fetchFiles(folder.id);
  };

  const handleBack = () => {
      if (folderHistory.length === 0) return;
      const newHistory = [...folderHistory];
      const prev = newHistory.pop();
      setFolderHistory(newHistory);
      setCurrentFolderId(prev?.id || null);
      fetchFiles(prev?.id || null);
  };

  const handleSelect = (item: FileItem) => {
    let newSelected;
    const isSelected = selectedItems.some(f => f.id === item.id);
    
    if (isSelected) {
      newSelected = selectedItems.filter(f => f.id !== item.id);
    } else {
      newSelected = [...selectedItems, item];
    }
    setSelectedItems(newSelected);
    // Propagate to parent (we need to update the parent interface to accept objects ideally, 
    // but for now passing names might break things if we don't update parent.
    // Let's assume onFileSelect expects FileItem[] now, we will update types in next steps)
    onFileSelect(newSelected); 
  };

  return (
    <div className={clsx(
      "fixed left-0 top-20 h-full bg-gray-50 border-r border-gray-200 transition-all duration-300 z-10 flex flex-col",
      isOpen ? "w-80" : "w-0 overflow-hidden"
    )}>
      <div className="p-4 border-b border-gray-200 space-y-3">
        <div className="flex justify-between items-center">
            <h2 className="font-semibold text-lg flex items-center gap-2">
            <Database size={20} className="text-blue-600"/> SharePoint
            </h2>
            <button 
                onClick={() => fetchFiles(currentFolderId, 'incremental')} 
                className="p-1.5 text-gray-500 hover:bg-gray-100 rounded-full transition"
                title="Sync Files (Incremental)"
            >
                <RefreshCw size={16} className={loading ? "animate-spin" : ""} />
            </button>
            <button 
                onClick={() => {
                   if(confirm("This will perform a full re-sync. Are you sure?")) {
                       fetchFiles(currentFolderId, 'full');
                   }
                }} 
                className="p-1.5 text-gray-500 hover:bg-red-50 hover:text-red-500 rounded-full transition"
                title="Hard Resync (Full)"
            >
                <Database size={16} />
            </button>
        </div>
        
        <div className="relative">
            <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
            <input 
                type="text" 
                placeholder="Search files..." 
                className="w-full pl-9 pr-3 py-2 text-sm border border-gray-200 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
            />
        </div>
      </div>

      <div className="px-4 flex-1 overflow-y-auto">
        {/* Navigation Controls */}
        <div className="flex gap-2 mb-4">
             {folderHistory.length > 0 && !searchQuery && (
                 <button onClick={handleBack} className="p-2 bg-gray-200 rounded hover:bg-gray-300 transition flex items-center gap-2 text-sm font-medium">
                     <ArrowLeft size={16} /> Back
                 </button>
             )}
        </div>

        <div className="space-y-2">
          {files.map(item => {
            const isSelected = selectedItems.some(f => f.id === item.id);
            return (
            <div 
              key={item.id} 
              className={twMerge(
                "p-3 rounded-md border cursor-pointer hover:bg-gray-100 transition flex items-center gap-2",
                isSelected ? "border-blue-500 bg-blue-50" : "border-gray-200"
              )}
              onClick={() => item.type === 'folder' ? handleFolderClick(item) : handleSelect(item)}
            >
              {item.type === 'folder' ? (
                  <Folder size={16} className="text-yellow-500 fill-yellow-500" />
              ) : (
                  <FileText size={16} className="text-gray-500" />
              )}
              <span className="text-sm truncate flex-1 text-left">{item.name}</span>
              {item.type === 'folder' && <ChevronRight size={14} className="text-gray-400"/>}
            </div>
            );
          })}
          {!loading && files.length === 0 && (
            <div className="text-center text-gray-500 text-sm mt-8 px-4">
              <p className="font-medium mb-2">No files found.</p>
              <p>Please upload files to your <b>OneDrive for Business / My Files</b> folder to see them here.</p>
            </div>
          )}
        </div>
      </div>
      
      <div className="p-4 border-t border-gray-200 text-xs text-gray-500">
        Selected: {selectedItems.length} files
      </div>
    </div>
  );
}
