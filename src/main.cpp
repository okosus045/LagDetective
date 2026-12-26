#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <csignal>
#include <ctime>
#include <cstdint>
#include <deque>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <mutex>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
#include <windows.h>
#include <tlhelp32.h>
#include <psapi.h>
#include <pdh.h>
#include <pdhmsg.h>
#include <commdlg.h>
#include <conio.h>
#else
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#endif
using namespace std;
namespace fs=std::filesystem;
using U=uint64_t;using Clock=chrono::steady_clock;
volatile sig_atomic_t interrupted=0;void on_signal(int){interrupted=1;}
double mono(){return chrono::duration<double>(Clock::now().time_since_epoch()).count();}
string utc(){time_t t=time(nullptr);tm out{};
#ifdef _WIN32
 gmtime_s(&out,&t);
#else
 gmtime_r(&t,&out);
#endif
 char b[40];strftime(b,sizeof b,"%Y-%m-%dT%H:%M:%SZ",&out);return b;}
string safe_name(string s){auto p=s.find_last_of("/\\");if(p!=string::npos)s=s.substr(p+1);for(char&c:s)if((unsigned char)c<32||c==127)c='?';return s.empty()?"Unknown":s;}
string valid_utf8(const string&s){string out;for(size_t i=0;i<s.size();){unsigned c=(unsigned char)s[i];if(c<128){out+=char(c);i++;continue;}size_t len=c>=0xc2&&c<=0xdf?2:c>=0xe0&&c<=0xef?3:c>=0xf0&&c<=0xf4?4:0;bool ok=len&&i+len<=s.size();if(ok){unsigned b=(unsigned char)s[i+1];if((c==0xe0&&b<0xa0)||(c==0xed&&b>=0xa0)||(c==0xf0&&b<0x90)||(c==0xf4&&b>=0x90))ok=false;for(size_t j=1;j<len;j++)if(((unsigned char)s[i+j]&0xc0)!=0x80)ok=false;}if(ok){out.append(s,i,len);i+=len;}else{out+="\xef\xbf\xbd";i++;}}return out;}
string quote(const string&s){ostringstream out;out<<"\"";for(unsigned char c:valid_utf8(s)){if(c=='"'||c=='\\')out<<'\\'<<char(c);else if(c<32)out<<"\\u"<<hex<<setw(4)<<setfill('0')<<int(c)<<dec;else out<<char(c);}out<<"\"";return out.str();}
struct Proc{U pid,birth;string name;optional<double>cpu,rss,io;};
struct Raw{double time=0;string utc;optional<double>total,idle,mem_total,mem_avail,disk,busy,disk_rate;vector<Proc>procs;size_t inaccessible=0;bool partial=false;};
struct Evidence{U pid,birth;string name;optional<double>cpu,rss,io;};
struct Sample{double time,elapsed;string utc;optional<double>cpu,ram,disk,busy;vector<Evidence>procs;size_t inaccessible;bool partial;};
optional<double> delta(optional<double>a,optional<double>b){if(!a||!b)return {};double d=*a-*b;return isfinite(d)&&d>=0?optional<double>(d):optional<double>{};}
Sample compare(const Raw&a,const Raw&b,unsigned cores){double dt=b.time-a.time;if(dt<=0||!cores)throw runtime_error("Invalid interval");Sample s{b.time,dt,b.utc,{},{},{},{},{},b.inaccessible,b.partial};auto total=delta(b.total,a.total),idle=delta(b.idle,a.idle);if(total&&*total>0&&idle&&*idle<=*total)s.cpu=100*(*total-*idle)/ *total;if(b.mem_total&&*b.mem_total>0&&b.mem_avail&&*b.mem_avail<=*b.mem_total)s.ram=100*(1-*b.mem_avail/ *b.mem_total);auto disk=delta(b.disk,a.disk),busy=delta(b.busy,a.busy);if(disk)s.disk=*disk/dt;else s.disk=b.disk_rate;if(busy)s.busy=*busy/dt;
 map<pair<U,U>,const Proc*>prev;for(auto&p:a.procs)prev[{p.pid,p.birth}]=&p;for(auto&p:b.procs){Evidence e{p.pid,p.birth,p.name,{},p.rss,{}};auto i=prev.find({p.pid,p.birth});if(i!=prev.end()){auto c=delta(p.cpu,i->second->cpu),io=delta(p.io,i->second->io);if(c)e.cpu=min(100.,*c/dt/cores*100);if(io)e.io=*io/dt;}s.procs.push_back(std::move(e));}return s;}
void peak(optional<double>&a,optional<double>b){if(b&&(!a||*b>*a))a=b;}
struct Rank{Evidence e;size_t count=0;};
struct Report{string marker_utc;double window=60,coverage=0;optional<double>age,cpu,ram,disk,busy;size_t samples=0,inaccessible=0;bool partial=false;vector<Sample>recent,gaps;vector<Rank>cpu_r,ram_r,io_r;};
struct History{double window;deque<Sample>data;size_t rows=0;bool evicted=false;explicit History(double w):window(w){}void add(Sample s){if(!data.empty()&&s.time<=data.back().time)throw runtime_error("Nonincreasing samples");rows+=s.procs.size();data.push_back(std::move(s));while(!data.empty()&&data.back().time-data.front().time>=window){rows-=data.front().procs.size();data.pop_front();}while(rows>200000||data.size()>1200){rows-=data.front().procs.size();data.pop_front();evicted=true;}}
 Report report(double marker,double interval)const{Report r;r.marker_utc=utc();r.window=window;map<pair<U,U>,Rank>m;optional<double>first,last;for(auto&s:data){if(s.time<=marker-window||s.time>marker)continue;if(!first)first=s.time-s.elapsed;last=s.time;r.samples++;r.partial=r.partial||s.partial;peak(r.cpu,s.cpu);peak(r.ram,s.ram);peak(r.disk,s.disk);peak(r.busy,s.busy);r.inaccessible=max(r.inaccessible,s.inaccessible);if(s.elapsed>1.75*interval){Sample copy=s;copy.procs.clear();r.gaps.push_back(std::move(copy));}if(s.time>marker-5){Sample copy=s;copy.procs.clear();r.recent.push_back(std::move(copy));}for(auto&e:s.procs){auto key=make_pair(e.pid,e.birth);auto i=m.find(key);if(i==m.end())i=m.emplace(key,Rank{e,0}).first;auto&x=i->second;x.count++;x.e.name=e.name;peak(x.e.cpu,e.cpu);peak(x.e.rss,e.rss);peak(x.e.io,e.io);}}
 if(first)r.coverage=min(window,marker-*first);
 if(last)r.age=marker-*last;
 r.partial=r.partial||evicted;
 auto rank=[&](optional<double> Evidence::*field){vector<Rank>v;for(auto&[key,x]:m)if(x.e.*field)v.push_back(x);sort(v.begin(),v.end(),[&](const Rank&a,const Rank&b){auto x=*(a.e.*field),y=*(b.e.*field);return x!=y?x>y:make_pair(a.e.pid,a.e.birth)<make_pair(b.e.pid,b.e.birth);});if(v.size()>5)v.resize(5);return v;};r.cpu_r=rank(&Evidence::cpu);r.ram_r=rank(&Evidence::rss);r.io_r=rank(&Evidence::io);return r;}
};
string opt(optional<double>x){if(!x)return "null";ostringstream s;s<<setprecision(15)<<*x;return s.str();}
string ranks(const vector<Rank>&v){ostringstream s;s<<"[";bool first=true;for(auto&a:v){if(!first)s<<",";first=false;s<<"{\"pid\":"<<a.e.pid<<",\"created\":"<<a.e.birth<<",\"name\":"<<quote(a.e.name)<<",\"peak_cpu_percent\":"<<opt(a.e.cpu)<<",\"peak_rss_bytes\":"<<opt(a.e.rss)<<",\"peak_io_bytes_per_sec\":"<<opt(a.e.io)<<",\"samples\":"<<a.count<<"}";}s<<"]";return s.str();}
string json(const Report&r){ostringstream s;s<<"{\"schema\":1,\"marker_utc\":"<<quote(r.marker_utc)<<",\"window_seconds\":"<<r.window<<",\"sample_count\":"<<r.samples<<",\"coverage_seconds\":"<<r.coverage<<",\"sample_age_seconds\":"<<opt(r.age)<<",\"partial\":"<<(r.partial?"true":"false")<<",\"system_peaks\":{\"cpu_percent\":"<<opt(r.cpu)<<",\"ram_percent\":"<<opt(r.ram)<<",\"disk_bytes_per_sec\":"<<opt(r.disk)<<",\"disk_busy_ms_per_sec\":"<<opt(r.busy)<<"},\"ranked\":{\"cpu\":"<<ranks(r.cpu_r)<<",\"ram\":"<<ranks(r.ram_r)<<",\"io\":"<<ranks(r.io_r)<<"},\"last_5_seconds\":[";bool first=true;for(auto&v:r.recent){if(!first)s<<",";first=false;s<<"{\"utc\":"<<quote(v.utc)<<",\"cpu_percent\":"<<opt(v.cpu)<<",\"ram_percent\":"<<opt(v.ram)<<",\"disk_bytes_per_sec\":"<<opt(v.disk)<<",\"elapsed_seconds\":"<<v.elapsed<<"}";}s<<"],\"sampling_gaps\":[";first=true;for(auto&v:r.gaps){if(!first)s<<",";first=false;s<<"{\"utc\":"<<quote(v.utc)<<",\"elapsed_seconds\":"<<v.elapsed<<"}";}s<<"],\"peak_inaccessible_processes\":"<<r.inaccessible<<",\"notes\":[\"Correlated evidence only; not proof of cause. CPU 100% is machine capacity. RSS may share pages. Windows process I/O includes non-disk I/O. Disk busy ms/s not a percent. Creation counter is OS-specific identity, not a portable timestamp. Gaps can indicate scheduling or suspend.\"]}\n";return s.str();}
string plain(const Report&r){ostringstream s;s<<"Window: "<<r.samples<<" samples / "<<fixed<<setprecision(2)<<r.coverage<<" s"<<(r.partial?" / PARTIAL":"")<<"\nPeak CPU "<<opt(r.cpu)<<"% | RAM "<<opt(r.ram)<<"% | disk "<<opt(r.disk)<<" B/s\nSampling gaps: "<<r.gaps.size()<<" | inaccessible max "<<r.inaccessible<<"\n";const vector<pair<string,const vector<Rank>*>>lists={{"CPU",&r.cpu_r},{"RAM",&r.ram_r},{"I/O",&r.io_r}};for(const auto&v:lists){s<<v.first<<" candidates:\n";for(auto&x:*v.second)s<<"  "<<x.e.name<<" ["<<x.e.pid<<"] CPU "<<opt(x.e.cpu)<<"% | RSS "<<opt(x.e.rss)<<" B | I/O "<<opt(x.e.io)<<" B/s\n";}s<<"Correlated observations, not proof of cause.\n";return s.str();}
#ifdef _WIN32
string utf8(const wchar_t*s){int n=WideCharToMultiByte(CP_UTF8,0,s,-1,nullptr,0,nullptr,nullptr);if(n<=0)return {};vector<char>b(n);WideCharToMultiByte(CP_UTF8,0,s,-1,b.data(),n,nullptr,nullptr);return string(b.data());}
wstring wide(const string&s){int n=MultiByteToWideChar(CP_UTF8,0,s.data(),int(s.size()),nullptr,0);if(n<=0)return {};wstring out(n,L'\0');MultiByteToWideChar(CP_UTF8,0,s.data(),int(s.size()),out.data(),n);return out;}
U ft(FILETIME f){return (U(f.dwHighDateTime)<<32)|f.dwLowDateTime;}
unsigned cores(){return max(1UL,GetActiveProcessorCount(ALL_PROCESSOR_GROUPS));}
struct Collector{PDH_HQUERY query=nullptr;PDH_HCOUNTER counter=nullptr;Collector(){if(PdhOpenQueryW(nullptr,0,&query)==ERROR_SUCCESS&&PdhAddEnglishCounterW(query,L"\\PhysicalDisk(_Total)\\Disk Bytes/sec",0,&counter)!=ERROR_SUCCESS){PdhCloseQuery(query);query=nullptr;}}~Collector(){if(query)PdhCloseQuery(query);}
 Raw collect(atomic<bool>&stop){Raw r;double start=mono();FILETIME idle,k,u,captured;GetSystemTimeAsFileTime(&captured);if(GetActiveProcessorGroupCount()==1&&GetSystemTimes(&idle,&k,&u)){r.total=double(ft(k)+ft(u))/1e7;r.idle=double(ft(idle))/1e7;}MEMORYSTATUSEX m{};m.dwLength=sizeof(m);if(GlobalMemoryStatusEx(&m)){r.mem_total=double(m.ullTotalPhys);r.mem_avail=double(m.ullAvailPhys);}if(query&&PdhCollectQueryData(query)==ERROR_SUCCESS){PDH_FMT_COUNTERVALUE v{};if(PdhGetFormattedCounterValue(counter,PDH_FMT_DOUBLE,nullptr,&v)==ERROR_SUCCESS&&(v.CStatus==PDH_CSTATUS_VALID_DATA||v.CStatus==PDH_CSTATUS_NEW_DATA)&&isfinite(v.doubleValue)&&v.doubleValue>=0)r.disk_rate=v.doubleValue;}
 HANDLE h=CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS,0);if(h==INVALID_HANDLE_VALUE){r.partial=true;}else{PROCESSENTRY32W e{};e.dwSize=sizeof(e);if(Process32FirstW(h,&e))do{if(stop||mono()-start>2||r.procs.size()+r.inaccessible>=2048){r.partial=true;break;}HANDLE p=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,e.th32ProcessID);if(!p){r.inaccessible++;continue;}FILETIME c,x,kernel,user;if(!GetProcessTimes(p,&c,&x,&kernel,&user)||ft(c)>ft(captured)){CloseHandle(p);r.inaccessible++;continue;}Proc v{e.th32ProcessID,ft(c),safe_name(utf8(e.szExeFile)),double(ft(kernel)+ft(user))/1e7,{},{}};PROCESS_MEMORY_COUNTERS pm{};pm.cb=sizeof(pm);if(GetProcessMemoryInfo(p,&pm,sizeof pm))v.rss=double(pm.WorkingSetSize);IO_COUNTERS io{};if(GetProcessIoCounters(p,&io))v.io=double(io.ReadTransferCount)+double(io.WriteTransferCount);CloseHandle(p);r.procs.push_back(std::move(v));}while(Process32NextW(h,&e));else r.partial=true;CloseHandle(h);}r.time=(start+mono())/2;r.utc=utc();return r;}
};
#else
unsigned cores(){return max(1u,thread::hardware_concurrency());}
optional<Proc> proc_stat(U pid,double ticks,double pages){ifstream f("/proc/"+to_string(pid)+"/stat",ios::binary);char b[4096];f.read(b,sizeof b);string s(b,size_t(f.gcount()));auto l=s.find('('),r=s.rfind(')');if(l==string::npos||r==string::npos||r<=l||r+2>=s.size())return {};istringstream in(s.substr(r+2));vector<string>v;string z;while(in>>z)v.push_back(z);if(v.size()<22)return {};try{Proc p{pid,stoull(v[19]),safe_name(s.substr(l+1,r-l-1)),(double(stoull(v[11]))+double(stoull(v[12])))/ticks,{},{}};auto rs=stoll(v[21]);if(rs>=0)p.rss=double(rs)*pages;return p;}catch(...){return {};}}
struct Collector{Raw collect(atomic<bool>&stop){Raw r;double start=mono();ifstream cpu("/proc/stat");string line;if(getline(cpu,line)){istringstream in(line);string k;in>>k;vector<double>v;double n;while(in>>n)v.push_back(n);if(k=="cpu"&&v.size()>=4){double sum=0;for(size_t i=0;i<min(size_t(8),v.size());i++)sum+=v[i];r.total=sum;r.idle=v[3]+(v.size()>4?v[4]:0);}}
 ifstream mem("/proc/meminfo");while(getline(mem,line)){istringstream in(line);string k,unit;double n;if(in>>k>>n>>unit&&unit=="kB"){if(k=="MemTotal:")r.mem_total=n*1024;if(k=="MemAvailable:")r.mem_avail=n*1024;}}
 ifstream disk("/proc/diskstats");double sum=0,busy=0;bool found=false;while(getline(disk,line)){istringstream in(line);unsigned maj,min;string name;if(!(in>>maj>>min>>name))continue;if(name.rfind("loop",0)==0||name.rfind("ram",0)==0||name.rfind("dm-",0)==0||name.rfind("md",0)==0)continue;error_code ec;if(!fs::exists(fs::path("/sys/class/block")/name,ec)||fs::exists(fs::path("/sys/class/block")/name/"partition",ec))continue;vector<double>v;double x;while(in>>x)v.push_back(x);if(v.size()>=11){sum+=(v[2]+v[6])*512;busy+=v[9];found=true;}}if(found){r.disk=sum;r.busy=busy;}
 long ticks=sysconf(_SC_CLK_TCK),pages=sysconf(_SC_PAGESIZE);if(ticks<=0||pages<=0){r.partial=true;}else{error_code ec;for(fs::directory_iterator i("/proc",ec),e;!ec&&i!=e;i.increment(ec)){if(stop||mono()-start>2||r.procs.size()+r.inaccessible>=2048){r.partial=true;break;}string n=i->path().filename().string();if(n.empty()||!all_of(n.begin(),n.end(),[](char c){return c>='0'&&c<='9';}))continue;U pid;try{pid=stoull(n);}catch(...){continue;}auto p=proc_stat(pid,ticks,pages);if(!p){r.inaccessible++;continue;}ifstream io(i->path()/"io");optional<double>rd,wr;while(getline(io,line)){istringstream in(line);string k;double x;if(in>>k>>x&&x>=0){if(k=="read_bytes:")rd=x;if(k=="write_bytes:")wr=x;}}if(rd&&wr)p->io=*rd+*wr;auto later=proc_stat(pid,ticks,pages);if(!later||later->birth!=p->birth){r.inaccessible++;continue;}r.procs.push_back(std::move(*p));}if(ec)r.partial=true;}r.time=(start+mono())/2;r.utc=utc();return r;}};
#endif
void write_new(const fs::path&p,const string&s){
#ifdef _WIN32
 HANDLE h=CreateFileW(p.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);if(h==INVALID_HANDLE_VALUE)throw runtime_error("Cannot create new output");DWORD n=0;BOOL ok=WriteFile(h,s.data(),DWORD(s.size()),&n,nullptr);CloseHandle(h);if(!ok||n!=s.size())throw runtime_error("Partial new report may remain");
#else
 int fd=open(p.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);if(fd<0)throw runtime_error("Cannot create new output");size_t n=0;while(n<s.size()){ssize_t z=write(fd,s.data()+n,s.size()-n);if(z<=0){close(fd);throw runtime_error("Partial new report may remain");}n+=size_t(z);}close(fd);
#endif
}
void validate(double interval,double window,double duration){if(!isfinite(interval)||interval<.25||interval>10||!isfinite(window)||window<5||window>300||!isfinite(duration)||duration<0)throw runtime_error("Interval 0.25..10s, window 5..300s, duration >=0");}
void require(bool b){if(!b)throw runtime_error("Synthetic check failed");}
void test(){Raw a,b;a.time=10;b.time=12;a.total=100;b.total=120;a.idle=40;b.idle=50;b.mem_total=100;b.mem_avail=25;a.disk=100;b.disk=300;a.busy=10;b.busy=50;
 a.procs={{1,10,"alpha",2.,100.,200.},{2,20,"old",1.,100.,100.}};b.procs={{1,10,"alpha",4.,200.,300.},{2,21,"new",1.,500.,150.}};auto s=compare(a,b,2);require(s.cpu==50&&s.ram==75&&s.disk==100&&s.busy==20);require(s.procs[0].cpu==50&&s.procs[0].io==50);require(!s.procs[1].cpu&&!s.procs[1].io);History h(5);h.add(s);auto r=h.report(12,1);require(r.samples==1&&r.cpu_r[0].e.pid==1&&r.ram_r[0].e.pid==2&&r.gaps.size()==1);require(r.coverage==2&&r.age==0);require(h.report(20,1).samples==0);require(!delta(1.,2.));b.time=18;h.add(compare(a,b,2));require(h.data.size()==1);require(json(r).find("Correlated evidence only")!=string::npos);cout<<"Synthetic counter, PID identity, bounded history, ranking and gap checks passed\n";}
int console_action(){
#ifdef _WIN32
 if(!_kbhit())return 0;int c=_getch();if(c=='q'||c=='Q')return 2;if(c=='\r'||c=='\n')return 1;return 0;
#else
 if(!isatty(STDIN_FILENO))return 0;
 pollfd p{STDIN_FILENO,POLLIN,0};if(poll(&p,1,0)<=0)return 0;string line;if(!getline(cin,line))return 2;return line=="q"||line=="quit"||line=="exit"?2:1;
#endif
}
#ifdef _WIN32
namespace gui {
 HWND mainw,output,startbtn,stopbtn,markbtn,savebtn,status,chart;thread worker;atomic<bool> stop{false},done{false};mutex mu;optional<History> history;optional<Report> marked;string failure;double interval=1,window=60;
 void show(const Report&r){string cr;for(char c:plain(r)){if(c=='\n')cr+='\r';cr+=c;}SetWindowTextW(output,wide(cr).c_str());}
 void controls(){bool running=worker.joinable();EnableWindow(startbtn,!running);EnableWindow(stopbtn,running);EnableWindow(markbtn,history.has_value());EnableWindow(savebtn,marked.has_value());}
 void begin(){if(worker.joinable())return;stop=false;done=false;failure.clear();{lock_guard<mutex>l(mu);history.emplace(window);}marked.reset();SetWindowTextW(status,L"Recording locally / CPU teal, RAM amber / no file writes");worker=thread([]{try{Collector c;auto a=c.collect(stop);while(!stop){auto end=Clock::now()+chrono::duration<double>(interval);while(!stop&&Clock::now()<end)this_thread::sleep_for(chrono::milliseconds(20));if(stop)break;auto b=c.collect(stop);if(stop)break;auto s=compare(a,b,cores());{lock_guard<mutex>l(mu);history->add(std::move(s));}a=std::move(b);}}catch(const exception&e){failure=e.what();}done=true;});controls();}
 void mark(){if(!history)return;{lock_guard<mutex>l(mu);marked=history->report(mono(),interval);}show(*marked);SetWindowTextW(status,L"Freeze marker captured / evidence, not cause");controls();}
 void draw(DRAWITEMSTRUCT*d){HDC dc=d->hDC;RECT box=d->rcItem;HBRUSH bg=CreateSolidBrush(RGB(26,38,52));FillRect(dc,&box,bg);DeleteObject(bg);vector<tuple<double,optional<double>,optional<double>>> points;{lock_guard<mutex>l(mu);if(history)for(auto&s:history->data)points.emplace_back(s.time,s.cpu,s.ram);}if(points.empty())return;double last=get<0>(points.back());auto plot=[&](int kind,COLORREF color){HPEN pen=CreatePen(PS_SOLID,2,color);auto old=SelectObject(dc,pen);bool started=false;for(auto&v:points){auto n=kind==0?get<1>(v):get<2>(v);if(!n){started=false;continue;}int x=box.left+8+int((box.right-box.left-16)*(1-(last-get<0>(v))/window));int y=box.bottom-8-int((box.bottom-box.top-16)*clamp(*n,0.,100.)/100);if(started)LineTo(dc,x,y);else MoveToEx(dc,x,y,nullptr);started=true;}SelectObject(dc,old);DeleteObject(pen);};plot(0,RGB(100,216,198));plot(1,RGB(244,189,120));}
 void finish(){InvalidateRect(chart,nullptr,FALSE);if(!done||!worker.joinable())return;worker.join();done=false;if(!marked)mark();SetWindowTextW(status,failure.empty()?L"Recorder stopped":wide(failure).c_str());controls();}
 HWND control(const wchar_t*cls,const wchar_t*label,DWORD style,int id){HWND h=CreateWindowExW(0,cls,label,WS_CHILD|WS_VISIBLE|style,0,0,0,0,mainw,(HMENU)(INT_PTR)id,GetModuleHandleW(nullptr),nullptr);SendMessageW(h,WM_SETFONT,(WPARAM)GetStockObject(DEFAULT_GUI_FONT),TRUE);return h;}
 LRESULT CALLBACK proc(HWND h,UINT msg,WPARAM wp,LPARAM lp){switch(msg){case WM_CREATE:mainw=h;startbtn=control(L"BUTTON",L"Start recording",BS_PUSHBUTTON,1);stopbtn=control(L"BUTTON",L"Stop",BS_PUSHBUTTON,2);markbtn=control(L"BUTTON",L"Mark freeze",BS_PUSHBUTTON,3);savebtn=control(L"BUTTON",L"Export marker",BS_PUSHBUTTON,4);status=control(L"STATIC",L"Local bounded resource sampling. No background autostart.",SS_LEFT,5);chart=control(L"STATIC",L"",SS_OWNERDRAW,7);output=control(L"EDIT",L"",WS_BORDER|WS_VSCROLL|ES_MULTILINE|ES_AUTOVSCROLL|ES_READONLY|ES_NOHIDESEL,6);controls();SetTimer(h,1,100,nullptr);return 0;
 case WM_SIZE:{int w=LOWORD(lp),height=HIWORD(lp);MoveWindow(startbtn,12,12,130,28,TRUE);MoveWindow(stopbtn,150,12,78,28,TRUE);MoveWindow(markbtn,236,12,115,28,TRUE);MoveWindow(savebtn,359,12,125,28,TRUE);MoveWindow(status,12,48,max(60,w-24),25,TRUE);MoveWindow(chart,12,77,max(60,w-24),115,TRUE);MoveWindow(output,12,200,max(60,w-24),max(60,height-212),TRUE);return 0;}
 case WM_COMMAND:if(LOWORD(wp)==1)begin();else if(LOWORD(wp)==2)stop=true;else if(LOWORD(wp)==3)mark();else if(LOWORD(wp)==4&&marked){if(MessageBoxW(h,L"Report includes sampled process names and PIDs. Save locally?",L"Privacy",MB_YESNO)!=IDYES)return 0;wchar_t filename[32768]{};OPENFILENAMEW ofn{};ofn.lStructSize=sizeof(ofn);ofn.hwndOwner=h;ofn.lpstrFilter=L"JSON Files\0*.json\0\0";ofn.lpstrFile=filename;ofn.nMaxFile=32768;ofn.lpstrDefExt=L"json";ofn.Flags=OFN_PATHMUSTEXIST|OFN_NOCHANGEDIR;if(GetSaveFileNameW(&ofn))try{write_new(fs::path(filename),json(*marked));SetWindowTextW(status,L"New local report exported");}catch(const exception&e){MessageBoxW(h,wide(e.what()).c_str(),L"Export",MB_OK|MB_ICONERROR);}}return 0;
 case WM_DRAWITEM:if(wp==7){draw(reinterpret_cast<DRAWITEMSTRUCT*>(lp));return TRUE;}break;case WM_TIMER:finish();return 0;case WM_DESTROY:stop=true;if(worker.joinable())worker.join();PostQuitMessage(0);return 0;}return DefWindowProcW(h,msg,wp,lp);}
 int launch(double i,double w){interval=i;window=w;WNDCLASSW c{};c.lpfnWndProc=proc;c.hInstance=GetModuleHandleW(nullptr);c.lpszClassName=L"LagDetectiveNative";c.hCursor=LoadCursor(nullptr,IDC_ARROW);c.hbrBackground=(HBRUSH)(COLOR_WINDOW+1);RegisterClassW(&c);HWND h=CreateWindowW(c.lpszClassName,L"LagDetective — real resource observations",WS_OVERLAPPEDWINDOW|WS_VISIBLE,CW_USEDEFAULT,CW_USEDEFAULT,980,680,nullptr,nullptr,c.hInstance,nullptr);if(!h)return 1;MSG m;while(GetMessageW(&m,nullptr,0,0)>0){TranslateMessage(&m);DispatchMessageW(&m);}return 0;}
}
#endif
int main(int argc,char**argv){try{double interval=1,window=60,duration=0;bool quiet=false,gui=false;optional<fs::path>out;for(int i=1;i<argc;i++){string a=argv[i];auto val=[&](){if(i+1==argc)throw runtime_error("Missing option value");return string(argv[++i]);};auto number=[&](){auto s=val();size_t n;double x=stod(s,&n);if(n!=s.size())throw runtime_error("Invalid number");return x;};if(a=="--self-test"){test();return 0;}if(a=="--version"){cout<<"LagDetective native 0.2.0\n";return 0;}if(a=="--help"){cout<<"LagDetective [--interval 0.25..10] [--window 5..300] [--duration seconds] [--report new.json] [--quiet] [--gui]\n";return 0;}if(a=="--interval")interval=number();else if(a=="--window")window=number();else if(a=="--duration")duration=number();else if(a=="--report")out=fs::u8path(val());else if(a=="--quiet")quiet=true;else if(a=="--gui")gui=true;else throw runtime_error("Unknown option");}
 validate(interval,window,duration);if(gui){
#ifdef _WIN32
 return gui::launch(interval,window);
#else
 throw runtime_error("Native GUI is Windows-only");
#endif
 }
 signal(SIGINT,on_signal);atomic<bool>stop{false};History history(window);Collector collector;cout<<"Recording locally; Enter marks freeze, q/Ctrl-C stops.\n"<<flush;double start=mono();auto a=collector.collect(stop);double next=mono()+interval;while(!interrupted){if(duration&&mono()-start>=duration)break;int cmd=console_action();if(cmd==2)break;if(cmd==1)cout<<plain(history.report(mono(),interval))<<flush;if(mono()>=next){auto b=collector.collect(stop);auto s=compare(a,b,cores());if(!quiet)cout<<"CPU "<<opt(s.cpu)<<"% | RAM "<<opt(s.ram)<<"% | disk "<<opt(s.disk)<<" B/s\n"<<flush;history.add(std::move(s));a=std::move(b);next=mono()+interval;}this_thread::sleep_for(chrono::milliseconds(20));}
 if(duration&&!interrupted){auto b=collector.collect(stop);if(b.time>a.time)history.add(compare(a,b,cores()));}auto report=history.report(mono(),interval);cout<<plain(report);if(out)write_new(*out,json(report));return 0;}catch(const exception&e){cerr<<"LagDetective: "<<e.what()<<"\n";return 2;}}
