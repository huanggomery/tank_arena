// 星弧：在固定 60 Hz 规则下，将场景转换成逐帧危险区域，比较完整动作序列。
using namespace std;
constexpr double pi=3.141592653589793, da=3.4/60, dt=1./60;
constexpr int H=54;
struct P {
    double x=0,y=0;
    P operator+(P v)const{return {x+v.x,y+v.y};}
    P operator-(P v)const{return {x-v.x,y-v.y};}
    P operator*(double a)const{return {x*a,y*a};}
    double dot(P v)const{return x*v.x+y*v.y;}
    double cross(P v)const{return x*v.y-y*v.x;}
    double len2()const{return x*x+y*y;}
    double len()const{return sqrt(len2());}
    double ang()const{return atan2(y,x);}
};
double wrap(double a){return a-2*pi*floor((a+pi)/(2*pi));}
int turn(double a){return (a>da*.5)-(a<-.5*da);}
P unit(double a){return {cos(a),sin(a)};}
double dist2(P p,P x,P y){
    P d=y-x;
    return (p-x-d*clamp((p-x).dot(d)/max(d.len2(),1e-12),0.,1.)).len2();
}
struct Body {P p;double a,v;};
struct Tank {
    Body z;
    int id,item; double ttl,charge,fan,shield,pts;
};
struct Memory {
    double prev=0,omega=0;
    int seen=-1,shot=-99;
};
struct Wall {double x,y,X,Y;};
struct Span {P a,b; double start,len;};
struct Ray {
    Span s[7]; int n=0;
    double gap(P p,int first=0)const{
        double d=1e10;
        for(int i=first;i<n;i++) d=min(d,dist2(p,s[i].a,s[i].b));
        return sqrt(d);
    }
};
struct Danger {P x,y;double r,weight;int kind;};
struct Key {int m=0,t=0;};
struct Ball {int id;P p,v;int hops;double age;};
struct Drop {P p;int kind;};
struct World {
    int W=0,R=0,tick=0,ammo=0;
    bool final=false;
    double sp=340,left=0,cool=0;
    vector<Wall> walls;
    vector<vector<Wall>> local;
    vector<vector<int>> adj;
    vector<int> risk;
    vector<Tank> ts;
    vector<Ball> bs;
    vector<Drop> items;
    Memory mem[8];
    Tank me{};

    int lastId=-1;
    int cell(P p)const{return clamp(int(p.x/100),0,W-1)+W*clamp(int(p.y/100),0,R-1);}
    P center(int i)const{return {50.+100*(i%W),50.+100*(i/W)};}

    // 地图只含水平、竖直墙。同一顶点相交的两个法向分别处理。
    double hit(P p,P v,double limit,int& mask)const{
        double a=abs(v.x)>1e-10?1/v.x:1e20,b=abs(v.y)>1e-10?1/v.y:1e20;
        mask=0;
        for(auto w:walls){
            bool x=w.x==w.X;
            double d=x?(w.x-p.x)*a:(w.y-p.y)*b;
            if(d<1e-7 || d>limit+1e-7)continue;
            double c=x?p.y+v.y*d:p.x+v.x*d;
            if(c<(x?w.y:w.x)-1e-7 || c>(x?w.Y:w.X)+1e-7)continue;
            if(d<limit-1e-7)mask=0;
            mask|=x?1:2; limit=d;
        }
        return limit;
    }
    Ray ray(P p,P v,double L,int k)const{
        Ray r;
        double at=0;
        for(int i=0;i<=k && i<7 && L>.0001;++i){
            int mask;
            double t=hit(p,v,L,mask);
            P q=p+v*t;
            r.s[r.n++]={p,q,at,t};
            if(!mask)break;
            if(mask&1)v.x=-v.x;
            if(mask&2)v.y=-v.y;
            p=q+v*.0001; at+=t;L-=t;
        }
        return r;
    }
    bool clear(P a,P b)const{
        int m; hit(a,b-a,.999999,m);return !m;
    }
    bool open(P a,P b)const{
        // 走廊拐角需要给圆形角色留出空间。
        for(P u:{P{14.5,14.5},P{-14.5,14.5},P{14.5,-14.5},P{-14.5,-14.5}})
            if(!clear(a+u,b+u))return false;
        return true;
    }
    void build(){
        local.assign(W*R,{});adj.assign(W*R,{});
        for(int i=0;i<W*R;i++){
            P p=center(i);
            for(auto w:walls)if(w.x<=p.x+68 && w.X>=p.x-68 && w.y<=p.y+68 && w.Y>=p.y-68)
                local[i].push_back(w);
            for(int j:{i+1,i-1,i+W,i-W})
                if(j>=0 && j<W*R && (center(j)-p).len2()<10001 && clear(p,center(j)))adj[i].push_back(j);
        }
    }
    Body step(Body z,int m,int t,bool cars=false)const{
        double v=z.v,limit=m>0?150.:(m<0?-100.:0);
        if(m*v<0){
            double q=abs(v)-1100*dt;
            v=copysign(1.,v)*(q>=0?q:q*9./11);
        }else{
            double dv=(abs(limit)>abs(v)?900.:1100.)*dt;
            v+=clamp(limit-v,-dv,dv);
        }
        z.a+=da*t;
        P u=unit(z.a),p=z.p+u*(v*dt);
        auto& nearby=local[cell(p)];
        for(int it=0;it<3;it++){
            bool changed=false;
            if(cars)for(size_t j=1;j<ts.size();j++){
                P d=p-ts[j].z.p;double l=d.len2();
                if(l<784 && l>1e-10){p=p+d*(28/sqrt(l)-1);changed=true;}
            }
            for(auto w:nearby){
                P d=p-P{clamp(p.x,w.x,w.X),clamp(p.y,w.y,w.Y)};
                double l=d.len2();
                if(l<196 && l>1e-10){p=p+d*(14/sqrt(l)-1);changed=true;}
            }
            if(!changed)break;
        }
        p.x=clamp(p.x,14.,100.*W-14);p.y=clamp(p.y,14.,100.*R-14);
        double achieved=(p-z.p).dot(u)*60;
        return {p,z.a,clamp(achieved,min(0.,v),max(0.,v))};
    }
    bool read(const double* d,int n){
        if(n<13)return false;
        tick=d[0];left=d[1];W=d[2];R=d[3];final=d[4];sp=final?510:340;ammo=d[5];cool=d[6];
        int nw=d[7],nt=d[8],nb=d[9],np=d[10],nh=d[11],ny=d[12];
        if(nt<2||nt>8||W<3||R<3||W>60||R>60||n!=13+4*nw+11*nt+7*nb+3*np+2*(nh+ny))return false;
        d+=13;
        if(nw){
            walls.clear();
            for(int i=0;i<nw;i++,d+=4)walls.push_back({min(d[0],d[2]),min(d[1],d[3]),max(d[0],d[2]),max(d[1],d[3])});
            build();
        }
        if(local.size()!=size_t(W*R))return false;
        ts.clear();bs.clear();items.clear();risk.assign(W*R,0);
        for(int i=0;i<nt;i++,d+=11){
            int j=d[0]; if(j<0||j>7)return false;
            ts.push_back({{{d[1],d[2]},d[3],d[4]},j,int(d[5]),d[6],d[7],d[8],d[9],d[10]});
            auto& f=mem[j];
            f.omega=tick==f.seen+1?.55*f.omega+.45*wrap(d[3]-f.prev):0;
            f.prev=d[3];f.seen=tick;
        }
        me=ts[0];
        for(int i=0;i<nb;i++,d+=7){
            bs.push_back({int(d[0]),{d[1],d[2]},{d[3],d[4]},int(d[5]),d[6]});
            if(d[0]>=0 && d[0]<8 && d[6]<.04)mem[int(d[0])].shot=tick-int(round(d[6]*60));
        }
        for(int i=0;i<np;i++,d+=3)items.push_back({{d[0],d[1]},int(d[2])});
        for(int i=0;i<nh+ny;i++,d+=2)risk[cell({d[0]*100,d[1]*100})]=i<nh?2:1;
        return true;
    }
    int focus=1,nearId=1;
    bool shieldPush=false,evac=false,duel=false,fetch=false,guarded=false,closeCar=false;
    P waypoint;
    double range=0,face=0,goal=0,desired=0;
    array<vector<Danger>,H+1> danger;
    int lastRisk=0,earliest=H+1;
    // 用非负边权规划通路。先撤离预警区；安全时比较道具、地形和接触收益。
    void plan(){
        P p=me.z.p;
        int start=cell(p),N=W*R;
        evac=risk[start]!=0;fetch=false;duel=false;
        guarded=me.shield>.08;
        double best=1e9,nd=1e9;
        focus=nearId=1;
        for(int i=1;i<int(ts.size());i++){
            auto& e=ts[i];P v=e.z.p-p; double d=v.len();
            if(d<nd)nearId=i,nd=d;
            double sc=d+(!clear(p,e.z.p)?490:0)+65*(e.shield>0)-24*(lastId==e.id)
                     -35*(e.charge>0)-min(25.,max(0.,e.pts-me.pts)*4);
            if(sc<best)best=sc,focus=i;
        }
        closeCar=nd<105;
        auto& e=ts[focus];
        P offset=e.z.p-p; range=offset.len();
        face=abs(wrap((p-e.z.p).ang()-e.z.a));
        lastId=e.id;
        duel=clear(p,e.z.p) && range<510 && (!evac||range<105);
        // 撤离优先。护盾还够接近对手或能及时开启时，才把它计为主动接近的优势。
        shieldPush=!evac && ammo>0 && e.shield<=0 &&
                   (me.shield>.65 || (me.item==1 && me.ttl>.4));
        const bool advantage=shieldPush||face>1.65;
        desired=(advantage?117.:245.)+50*(ammo<2)+45*(e.shield>0);
        if(final)desired=140;
        goal=offset.ang();
        // 无需转点时避免每帧扫描全图。
        if(duel && !evac && (range<235 || items.empty() || me.item==2)){
            waypoint=e.z.p;return;
        }
        vector<double> cost(N,1e9),tax(N);
        vector<int> prev(N,-1);
        for(int i=0;i<N;i++)tax[i]=risk[i]==2?85:risk[i]==1?6:0;
        if(!evac)for(size_t i=1;i<ts.size();i++){
            int c=cell(ts[i].z.p);
            tax[c]+=1.7;
            for(int j:adj[c])tax[j]+=.85;
        }
        priority_queue<pair<double,int>> q;
        cost[start]=0;q.emplace(0,start);
        while(!q.empty()){
            auto [neg,i]=q.top();q.pop();
            if(-neg>cost[i])continue;
            for(int j:adj[i])if(cost[j]>cost[i]+tax[j]+1){
                cost[j]=cost[i]+tax[j]+1;prev[j]=i;q.emplace(-cost[j],j);
            }
        }
        int pick=start;best=1e10;
        P target=p,enemy=ts[nearId].z.p;
        // 前半局远离对手且没有道具可争时，先占靠近中心的岔路口，给下一次转点留出多个方向。
        const bool roam=!evac && !duel && !shieldPush && !me.item && items.empty() && nd>300 && left>60;
        for(int i=0;i<N;i++){
            if(cost[i]>1e8||risk[i])continue;
            P pt=center(i);
            double d=(enemy-pt).len();
            double val;
            if(evac){
                val=cost[i]-.14*adj[i].size();
            }else if(roam){
                P mid{50.*W,50.*R};
                val=.35*cost[i]+.008*(pt-mid).len()-.48*adj[i].size()+.012*max(0.,300-d);
            }else{
                val=cost[i]*.61+.012*abs(d-(advantage?139:277))-.26*adj[i].size();
                if(d<495 && clear(pt,enemy))val-=1.5;
            }
            if(!evac && d<180 && !advantage)val+=(180-d)*.023;
            if(val<best)best=val,pick=i,target=pt;
        }
        // 道具具有占领和阻断双重收益。按手中资源和对手剩余路程折价。
        if(!evac)for(auto& a:items){
            int c=cell(a.p);
            if(risk[c])continue;
            double value=a.kind==1?14:a.kind==2?15:7;
            if(me.item && me.ttl>3){
                if(me.item==a.kind || (me.item!=3 && a.kind==3))continue;
                value-=me.item==3?4:8;
            }
            double enemyD=1e9;
            for(size_t j=1;j<ts.size();j++)enemyD=min(enemyD,(ts[j].z.p-a.p).len());
            double val=cost[c]-value+(enemyD+80<(a.p-p).len()?3.:0);
            if(val<best)best=val,pick=c,target=a.p,fetch=true;
        }
        if(!roam && !evac && !fetch && !duel && (target-p).len()<24 && nd>300){
            // 长时间无接触时向有岔路的邻格移动，避免停在封闭角落。
            for(int c:adj[start])if(!risk[c] && (center(c)-enemy).len()<nd+25){
                pick=c;target=center(c);break;
            }
        }
        waypoint=target;
        if(pick!=start){
            int c=pick;
            while(c!=start && prev[c]>=0){
                if(open(p,waypoint))break;
                if(prev[c]==start){waypoint=center(c);break;}
                c=prev[c];waypoint=center(c);
            }
        }
        if(fetch && range>255)duel=false;
        if(!duel){
            goal=(waypoint-p).ang();
            if(!fetch && !evac && nd<320 && (waypoint-p).len()<50)
                goal=(enemy-p).ang();
        }
    }

    // 每条弹道只做一次反射展开，之后所有动作共享同一个逐帧距离场。
    void put(int k,P x,P y,double r,double weight,int kind){
        if(k<1||k>H || dist2(me.z.p,x,y)>pow(2.5*k+r+20,2))return;
        danger[k].push_back({x,y,r,weight,kind});
        lastRisk=max(lastRisk,k);
        if(kind==0)earliest=min(earliest,k);
    }
    void forecast(){
        lastRisk=0;earliest=H+1;
        for(auto& v:danger)v.clear();
        P p=me.z.p;
        for(auto b:bs){
            double speed=b.v.len(),df=speed/60,L=min(6-b.age,H*dt)*speed;
            if(speed<1 || (b.p-p).len()>L+H*2.5+32)continue;
            auto tr=ray(b.p,b.v*(1/speed),L,b.hops);
            for(int j=0;j<tr.n;j++){
                Span s=tr.s[j];
                if(s.len<1e-6)continue;
                bool own=b.id==me.id;
                double from=s.start,to=s.start+s.len;
                if(own&&j==0&&b.hops==6)from=max(from,(.15-b.age)*speed);
                P dir=(s.b-s.a)*(1/s.len);
                for(int k=int(from/df)+1;k<=min(H,int(ceil(to/df)));k++){
                    P a=s.a+dir*(max(from,(k-1)*df)-s.start);
                    P c=s.a+dir*(min(to,k*df)-s.start);
                    put(k,a,c,18,own?1.2:1.,0);
                }
            }
        }
        for(size_t i=1;i<ts.size();i++){
            auto e=ts[i];P q=e.z.p,v=p-q;double d=v.len();
            if(e.charge>0||e.item==2){
                auto tr=ray(q,unit(e.z.a),1200,5);
                int k=e.charge>0?max(1,int(ceil(e.charge*60-1e-7))):14;
                for(int j=0;j<tr.n;j++)put(k,tr.s[j].a,tr.s[j].b,14,1,e.charge>0?0:2);
            }
            if(d>300 || e.charge>0 || abs(wrap(v.ang()-e.z.a))>.35 || !clear(q,p))continue;
            // 对手的动作尚未公布。仅把短期可能出现的来弹记成软代价。
            int wait=max(0,mem[e.id].shot+12-tick);
            if(wait>6)continue;
            P dir=unit(e.z.a);
            double speed=sp/60;
            for(int k=wait+1;k<=min(H,wait+int(d/(speed-2.5))+2);k++){
                P a=q+dir*(20+(k-wait-1)*speed);
                put(k,a,a+dir*speed,18,d<165?.46:.12,1);
            }
        }
    }
    // 覆盖不同转向、加减速下的未来位置。只有在蓄力期间仍有安全余量才锁定。
    int laserAim(){
        if(me.item!=2||evac)return 99;
        P p=me.z.p;
        if(!guarded){
            for(int k=1;k<=19;k++)for(auto& b:danger[k])
                if(b.kind!=2 && dist2(p,b.x,b.y)<pow(b.r+3,2))return 99;
            if(duel&&range<143&&face<.85&&ts[focus].charge==0)return 99;
        }
        int K=duel?13:36;
        array<array<array<P,9>,51>,8> paths;
        for(size_t i=1;i<ts.size();++i){
            int a=0;
            for(int m=-1;m<=1;m++)for(int t=-1;t<=1;t++){
                auto z=ts[i].z;
                for(int k=1;k<=14+K;k++){
                    if(k>ceil(ts[i].charge*60))z=step(z,m,t);
                    if(k>=14)paths[i][k][a]=z.p;
                }
                ++a;
            }
        }
        double best=1e9;int opt=99;
        for(int i=-K;i<=K;i++){
            auto r=ray(p,unit(me.z.a+da*i),1200,5);
            if(r.gap(p,1)<19)continue;
            for(size_t j=1;j<ts.size();j++){
                int k=14+min(5,abs(i));
                auto &e=ts[j];
                if(e.shield>k*dt||r.gap(e.z.p)>k*2.5+23)continue;
                double worst=0,avg=0;
                for(P x:paths[j][k]){
                    double d=r.gap(x);
                    worst=max(worst,d);avg+=d/9;
                }
                if(worst>(me.ttl<1.25?19:i?17:13.4))continue;
                double score=worst+.17*avg+abs(i)*.56;
                if(score<best)best=score,opt=i;
            }
        }
        return opt;
    }
    // 对每个可能的转向检查实际移动后的发射位置。以多个未来而非单点计算收益。
    double shot(Body z,bool fan){
        if(!ammo || cool>dt)return 0;
        double value=0;
        for(int h=fan?-1:0;h<=(fan?1:0);h++){
            P u=unit(z.a+h*pi/15);
            auto r=ray(z.p,u,20+6*sp,6);
            if(!r.n || r.s[0].len<21)return 0;
            double localScore=0,soon=1e9;
            for(int j=0;j<r.n;j++){
                Span s=r.s[j]; if(s.start>490 || s.len<1e-6)break;
                P dir=(s.b-s.a)*(1/s.len);
                for(size_t i=1;i<ts.size();i++){
                    auto& e=ts[i];
                    P q=e.z.p;
                    double path=s.start+clamp((q-s.a).dot(dir),0.,s.len);
                    double time=max(0.,(path-25)/sp);
                    // 库存越低，越要为近战留弹。散弹、最终决战和对方蓄力时仍按原来的收益判断。
                    if(!fan && !final && e.charge<=0 && ammo<6 && path>130+35*ammo)continue;
                    if(time>1.43 || (time>1.0 && ammo<6))continue;
                    if(dist2(q,s.a,s.b)>pow(22+min(88.,time*165),2))continue;
                    P vel=unit(e.z.a)*e.z.v;
                    double omega=mem[e.id].omega;
                    double rate=0;
                    for(int test=0;test<4;test++){
                        P v=test==0?vel:test==1?P{}:test==2?vel*.55:unit(e.z.a+omega*min(12.,time*22))*e.z.v;
                        double t=max(0.,time-e.charge);
                        P f=q+v*min(.59,t);
                        f.x=clamp(f.x,14.,W*100.-14);f.y=clamp(f.y,14.,R*100.-14);
                        if(!clear(q,f))f=q;
                        double along=clamp((f-s.a).dot(dir),0.,s.len);
                        double t2=max(0.,(s.start+along-23)/sp-e.charge);
                        if((f-q).len2()>.001)f=q+v*min(.6,t2);
                        P foot=s.a+dir*clamp((f-s.a).dot(dir),0.,s.len);
                        double gap=(f-foot).len();
                        if(gap>24 || !clear(foot,f))continue;
                        rate+=clamp((23-gap)/10,0.,1.)*(test==0?.34:test==1?.24:.21);
                    }
                    rate*=1./(1+.8*time+.23*j);
                    if(e.shield>time)rate*=range<200?.7:.43;
                    if(time<.18 && rate>.35)rate+=.3;
                    if(rate>.5)soon=min(soon,time);
                    localScore=max(localScore,rate);
                }
            }
            // 即使目标转向离开，也为自己的回弹保留逃生空间。
            for(int j=1;j<r.n;j++){
                auto s=r.s[j];double t=max(0.,(s.start-20)/sp);
                double a=dist2(z.p,s.a,s.b);
                double b=dist2(z.p+unit(z.a)*(z.v*min(t,.24)),s.a,s.b);
                double pad=t<.5?24:31;
                if(min(a,b)<pad*pad && !(soon<.085 && soon<t && !fan))return 0;
            }
            value=max(value,localScore);
        }
        double need=ammo>=6?.18:ammo>=4?.25:ammo>=2?.34:.45;
        if(range<178 || final)need*=.69;
        if(fan)need*=.79;
        return value>need?value:0;
    }
    // 近墙处留出变速距离。否则有些看起来能后撤的动作实际上一帧就会撞停。
    double room(P p)const{
        double r=2500;
        for(auto w:local[cell(p)]){
            P u{clamp(p.x,w.x,w.X),clamp(p.y,w.y,w.Y)};
            r=min(r,(u-p).len2());
        }
        return sqrt(r);
    }
    int phase=0;
    Key saved[H+1]{};
    struct Path {
        Key key[H+1];
        double cost=0;
        int hit=H+1;
        Body end{};
    };
    // 搜索按短段组合控制，前半段精确计算，后半段检验转向后的风险。
    // 缓存上帧最优序列的后缀，避免每帧都把应急转弯推迟到下一帧。
    Path roll(int move,int steer,int cut,int after,int alt,double heading,int kind){
        Body z=me.z;
        Path path{};
        double cost=0,proximity=0,pred=0;
        P start=z.p;
        int horizon=min(H,max(21,lastRisk));
        for(int k=1;k<=horizon;k++){
            int t=turn(wrap(heading-z.a));
            int m=k<=cut?move:after;
            if(kind==1 && k<=cut)t=steer;
            if(kind==2 && k<=cut)t=k<=cut/2?steer:alt;
            if(kind==3 && k<H && saved[k+1].m!=8){m=saved[k+1].m;t=saved[k+1].t;}
            path.key[k]={m,t};
            z=step(z,m,t,closeCar&&k<=6);
            if(risk[cell(z.p)]==2)cost+=120;
            if(k<=lastRisk){
                for(auto& a:danger[k]){
                    double d=dist2(z.p,a.x,a.y);
                    if(d>1600)continue;
                    double margin=sqrt(d)-a.r;
                    if(a.kind==0){
                        double w=(1.-k*.011)*a.weight;
                        if(margin<.42+(k>13?.6:0)){
                            if(k<path.hit)path.hit=k;
                            cost+=.5*w;
                        }
                        proximity=max(proximity,w*pow(max(0.,8-margin),2));
                    }else{
                        double p=pow(max(0.,10-margin),2)*a.weight;
                        pred=max(pred,p*(a.kind==2?.16:.085));
                    }
                }
            }
            if(k==4||k==11||k==19){
                if(duel)cost+=.41*max(0.,27-room(z.p));
                cost+=abs(wrap(heading-z.a))*(duel?17.:5.);
                if(duel){
                    double d=(z.p-ts[focus].z.p).len();
                    if(!guarded && face<1.15)cost+=.10*max(0.,185-d);
                }
            }
        }
        path.end=z;
        if(path.hit<=H)cost+=60000+1000*(H-path.hit);
        cost+=proximity*.105+(guarded?0:pred);
        if(duel){
            double d=(z.p-ts[focus].z.p).len();
            cost+=.054*abs(d-desired)+abs(wrap(heading-z.a))*6;
            if(!guarded && face<1.25 && d<177)cost+=.14*(177-d);
        }else cost+=.31*((z.p-waypoint).len()-(start-waypoint).len());
        cost+=(path.key[1].m!=saved[1].m)*.48+(path.key[1].t!=saved[1].t)*.21;
        path.cost=cost;
        return path;
    }
    // 引擎先使用道具、再移动和拾取。用选定动作的落点判断能否在旧道具被覆盖前激活它。
    bool willPickUp(P next)const{
        for(const auto& item:items)
            if((next-item.p).len2()<=24*24)return true;
        return false;
    }
    void act(double* out){
        plan();forecast();
        int laser=laserAim();
        if(laser==0){out[3]=1;return;}
        P p=me.z.p;auto& e=ts[focus];
        bool turningLaser=laser!=99;
        // 对手在拐角近处，即便尚未出现视线，也保持车头朝向即将打开的出口。
        bool peek=!duel && !evac && (ts[nearId].z.p-p).len()<250 && (!fetch||(waypoint-p).len()>195);
        if(peek)goal=(ts[nearId].z.p-p).ang();
        if(duel){
            double time=max(0.,(range-26)/sp-e.charge);
            P v=unit(e.z.a)*e.z.v;
            P q=e.z.p+v*(min(time,.55)*.69);
            if(!clear(e.z.p,q)||!clear(p,q))q=e.z.p;
            goal=(q-p).ang();
        }
        if(turningLaser)goal=me.z.a+da*laser;
        double err=wrap(goal-me.z.a);
        int move=0,cut=11,after=0;
        if(duel){
            ++phase;
            // 短周期随距离变化。面对正向接近的对手，优先保留横移余地。
            int period=25,advance=11;
            if(range<193 && !guarded)advance=9;
            if(range>335)advance=14;
            int k=phase%period;
            move=k<advance?1:-1;cut=(k<advance?advance:period)-k;
            after=-move;
            if(range<178 && face<1.15 && !shieldPush){move=-1;cut=18;after=-1;}
            if(range>148 && (guarded||face>1.8) && ammo>0){move=1;cut=14;after=0;}
            if(shieldPush && range>90){move=after=1;cut=21;}
            // 背对目标时两段位移都要反向，保持原计划的进退顺序。
            if(abs(err)>1.5){move=-move;after=-after;}
        }else{
            double d=(waypoint-p).len();
            move=d>9 && abs(err)<1.12;
            if(!evac && !fetch && d<35 && (ts[nearId].z.p-p).len()<275)move=-1;
            if(move==0 && abs(err)>1.9 && d>25){goal+=pi;move=-1;}
            after=move;
        }
        if(peek && !turningLaser){
            move=after=abs(err)<1.55?-1:1;
            waypoint=p+unit(goal)*-100.;
        }
        if(turningLaser)move=after=0;
        Path best=roll(move,0,cut,after,0,goal,0);
        best.cost-=4.0;
        auto compare=[&](Path trial){
            if(trial.cost<best.cost)best=trial;
        };
        if(lastRisk>0){
            if(tick>0 && saved[2].m!=8)compare(roll(move,0,10,after,0,goal,3));
            for(int m:{-1,0,1}){
                compare(roll(m,0,21,m,0,goal,0));
                if(duel||earliest<=H)for(int k:{3,7,12,18})
                    compare(roll(m,0,k,m?-m:move,0,goal,0));
            }
            if(earliest<=H || best.cost>14 || (duel&&range<190)){
                for(int m:{-1,1})for(int t:{-1,1})for(int k:{6,13,22,35}){
                    compare(roll(m,t,k,m,0,goal,1));
                    compare(roll(m,t,k,-m,0,goal,1));
                    compare(roll(m,t,k,m,-t,goal,2));
                }
            }
            if(best.hit<=H){
                for(int m:{-1,0,1})for(int t:{-1,0,1})for(int k:{4,9,16,27,43})
                    for(int b:{-1,1})compare(roll(m,t,k,b,0,goal,1));
            }
        }
        auto [m,t]=best.key[1];
        const bool useFan=me.item==3 && duel && range<275 && ammo>=2;
        double quality=0;
        if(ammo>0 && cool<=dt && !turningLaser){
            for(int tt:{t,0,-1,1}){
                if(tt!=t && earliest<=12)continue;
                Body x=step(me.z,m,tt,closeCar);
                // 转向会改变落点，预先激活散弹时也要检查两侧的回弹。
                bool fan=useFan || me.fan>0 || (me.item==3 && willPickUp(x.p));
                double val=shot(x,fan);
                if(val>quality+(tt==t?0:.08)){
                    if(tt!=t && earliest<=H){
                        auto save=saved[1];
                        auto check=roll(m,tt,1,m,0,goal,1);
                        saved[1]=save;
                        if(check.hit<=H)continue;
                    }
                    quality=val;t=tt;
                }
            }
        }
        for(int i=1;i<=H;i++)saved[i]=i<=max(21,lastRisk)?best.key[i]:Key{8,0};
        bool replacingItem=(me.item==1 || me.item==3) && willPickUp(step(me.z,m,t,closeCar).p);
        bool shield=me.item==1 && !guarded && (replacingItem || best.hit<=23 ||
                    (duel && (range<122 || (range<158&&face<.36) || me.ttl<1)));
        bool fan=(me.item==3 && replacingItem) || (useFan && quality>0);
        out[0]=m;out[1]=t;out[2]=quality>0;out[3]=shield||fan;
    }
};
