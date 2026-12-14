import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE = '<node><interface name="org.tuiplatform.Dock"><method name="Attach"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method><method name="Visible"><arg type="b" direction="in"/></method><method name="Prepare"><arg type="s" direction="in"/></method><method name="Detach"/><method name="Status"><arg type="s" direction="out"/></method></interface></node>';
export default class Dock extends Extension {
    enable() {
        this.visible = false;
        this.windowIds = new Map();
        this.resizeAttempts = 0;
        this.preparedToken = null;
        this.preparedWindowIds = null;
        this.bus = Gio.DBusExportedObject.wrapJSObject(IFACE,this);
        this.bus.export(Gio.DBus.session,'/org/tuiplatform/Dock');
        this.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT,50,()=> {
            try { this.sync(); } catch(e) { this.status='Dock error: '+e.message; console.error(e); }
            return GLib.SOURCE_CONTINUE;
        });
    }
    watchHost(host) {
        if(this.watchedHost===host) return;
        this.unwatchHost();
        this.watchedHost=host;
        this.hostSignals=['position-changed','size-changed'].map(signal=>host.connect(signal,()=>{try {this.sync();} catch(e) {this.status='Dock error: '+e.message;}}));
    }
    unwatchHost() {
        if(this.watchedHost) for(const id of this.hostSignals||[]) this.watchedHost.disconnect(id);
        this.watchedHost=null; this.hostSignals=[];
    }
    Prepare(token) {
        // Snapshot existing desktop windows before a new IDE is launched.
        // If Electron ignores window.title, never attach an unrelated old window.
        this.preparedToken = token;
        this.preparedWindowIds = new Set(global.get_window_actors().map(a=>a.meta_window.get_stable_sequence()));
    }
    Attach(host, ide, x,y,w,h) {
        if(this.hostToken!==host || this.ideToken!==ide) {
            if(this.ide && this.ideToken!==ide) this.ide.minimize();
            this.hostId=null;
            this.ideId=this.windowIds.get(ide) ?? null;
            this.ide=null;
            this.resizeAttempts=0;
            this.spawnBaseline = this.preparedToken===ide ? this.preparedWindowIds : null;
        }
        this.hostToken=host; this.ideToken=ide;
        const next=[x,y,w,h];
        if(String(next)!==String(this.rect)) this.resizeAttempts=0;
        this.rect=next;
        this.visible=true;
        this.sync();
    }
    Status() { return this.status || 'Waiting for attachment'; }
    Visible(value) { this.visible=value; }
    Detach() { this.unwatchHost(); this.hostId=null; this.ideId=null; if(this.ide) this.ide.unminimize(); this.hostToken=null; this.ideToken=null; this.ide=null; }
    sync() {
        if(!this.hostToken) return;
        const windows=global.get_window_actors().map(a=>a.meta_window);
        const host=windows.find(w=>w.get_stable_sequence()===this.hostId) || windows.find(w=>(w.get_title()||'').includes(this.hostToken)) || windows.find(w=>String(w.get_pid())===this.hostToken );
        const normalize=v=>(v||'').toLowerCase().replace(/\.desktop$/,'').replace(/[^a-z0-9]/g,'');
        const aliases=v=>{
            const n=normalize(v);
            return ['gnomecalculator','orggnomecalculator','calculator'].includes(n)?'orggnomecalculator':n;
        };
        const windowIdentity=w=>[
            w.get_wm_class(),w.get_wm_class_instance(),
            w.get_gtk_application_id?.(),w.get_sandboxed_app_id?.(),
            Shell.WindowTracker.get_default().get_window_app(w)?.get_id()
        ].filter(Boolean);
        const isVscode=w=>windowIdentity(w).some(v=>
            ['code','codecode','comvisualstudiocode','visualstudiocode']
                .includes(normalize(v)));
        const titled=windows.filter(w=>w!==host &&
            (w.get_title()||'').includes(this.ideToken));
        const newCode=windows.filter(w=>w!==host && this.ideToken?.startsWith('TUI-IDE-')
            && this.spawnBaseline && !this.spawnBaseline.has(w.get_stable_sequence())
            && isVscode(w));
        const appCandidates=windows.filter(w=>w!==host && this.ideToken?.startsWith('app:')
            && windowIdentity(w).some(v=>this.ideToken.slice(4).split('|')
                .some(id=>aliases(v)===aliases(id))));
        // The freshly spawned Code window is only a fallback if the uniquely
        // tagged title is unavailable; never steal an older VS Code window.
        const candidates=this.ideToken?.startsWith('app:') ? appCandidates :
            titled.length ? titled : newCode;
        const ide=windows.find(w=>w.get_stable_sequence()===this.ideId)
            || (candidates.length===1 ? candidates[0]
                : candidates.find(w=>w===global.display.focus_window));
        if(!host) { this.status='Kitty host not found'; return; }
        if(!ide) { this.status=candidates.length>1?'Multiple matching application windows; focus the intended window':'Application window not found'; return; }
        if(this.ideId!==ide.get_stable_sequence()) this.resizeAttempts=0;
        this.ide=ide; this.ideId=ide.get_stable_sequence(); this.windowIds.set(this.ideToken,this.ideId);
        this.hostId=host.get_stable_sequence();
        this.watchHost(host);
        if(host.minimized || !this.visible || host.get_workspace()!==global.workspace_manager.get_active_workspace()) {
            this.status='Dock hidden';
            if(!ide.minimized) ide.minimize();
            return;
        }
        this.status='Dock attached: host '+this.hostId+' IDE '+this.ideId;
        if(ide.minimized && this.resizeAttempts<10) ide.unminimize();
        if(ide.is_fullscreen()) ide.unmake_fullscreen();
        // GNOME Shell Meta.Window does not expose get_maximized() on all
        // versions. Query the horizontal/vertical state individually and
        // unmaximize before positioning an external application window.
        const horizontallyMaximized = typeof ide.get_maximized_horizontally === 'function'
            ? ide.get_maximized_horizontally() : Boolean(ide.maximized_horizontally);
        const verticallyMaximized = typeof ide.get_maximized_vertically === 'function'
            ? ide.get_maximized_vertically() : Boolean(ide.maximized_vertically);
        if(horizontallyMaximized || verticallyMaximized)
            ide.unmaximize(Meta.MaximizeFlags.BOTH);
        if(ide.get_workspace()!==host.get_workspace()) ide.change_workspace(host.get_workspace());
        // Never allow the external IDE's own maximize/fullscreen state to
        // replace tracking the Kitty content viewport when GNOME reflows it.
        const r=host.get_buffer_rect();
        const frame=host.get_frame_rect();
        const [x,y,w,h]=this.rect;
        const left=Math.max(frame.x,r.x+Math.round(r.width*x/1000));
        const top=Math.max(frame.y,r.y+Math.round(r.height*y/1000));
        const right=Math.min(frame.x+frame.width,r.x+Math.round(r.width*(x+w)/1000));
        const bottom=Math.min(frame.y+frame.height,r.y+Math.round(r.height*(y+h)/1000));
        const availableWidth=Math.max(1,right-left);
        const availableHeight=Math.max(1,bottom-top);
        // All managed applications fill the measured Kitty viewport exactly.
        // Prefer reporting a minimum-size constraint over floating across panels.
        const target=[left,top,availableWidth,availableHeight];
        if(String(target)!==String(this.lastTarget)) { this.resizeAttempts=0; this.lastTarget=target; }
        if(this.resizeAttempts>=30) { if(!ide.minimized) ide.minimize(); this.status='Dock blocked: application minimum size exceeds the Kitty viewport; enlarge Kitty'; return; }
        if(ide.minimized) ide.unminimize();
        const a=ide.get_frame_rect();
        if(a.width!==target[2]||a.height!==target[3]) ide.move_resize_frame(false,...target);
        const actual=ide.get_frame_rect();
        if(actual.x!==target[0]||actual.y!==target[1]) ide.move_frame(false,target[0],target[1]);
        // Keep the dock visible when Kitty receives focus, without forcibly
        // raising the IDE on every 50 ms layout poll.
        if(global.display.focus_window===host && this.lastRaisedHost!==this.hostId) {
            ide.raise();
            this.lastRaisedHost=this.hostId;
        } else if(global.display.focus_window!==host) {
            this.lastRaisedHost=null;
        }
        if(a.width>target[2]+2 || a.height>target[3]+2) this.status='Dock resizing: application may enforce minimum dimensions';
        const final=ide.get_frame_rect();
        if(final.x<left-2 || final.y<top-2 || final.x+final.width>right+2 || final.y+final.height>bottom+2) this.resizeAttempts++; else this.resizeAttempts=0;
        this.status=(this.resizeAttempts===0?'Dock attached v3: ':'Dock aligning v3: ')+
            'host '+this.hostId+' app '+this.ideId+' target '+target.join(',')+
            ' actual '+[final.x,final.y,final.width,final.height].join(',');
    }
    disable() {
        if(this.timer) GLib.source_remove(this.timer);
        this.Detach();
        this.bus?.unexport();
        this.bus=null;
    }
}
