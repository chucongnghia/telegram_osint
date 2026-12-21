const {chromium}=require('playwright-core');
const css=`body{margin:0;font-family:Arial,sans-serif;background:#fff}
.box{position:absolute;border:2px solid #5b3fb5;border-radius:10px;background:#f3effc;padding:8px 10px;font-size:15px;text-align:center;box-sizing:border-box;display:flex;flex-direction:column;justify-content:center}
.box b{display:block;font-size:16px;margin-bottom:4px;color:#2e1a6e}
.src{background:#e8f3fb;border-color:#1f6fa8}.src b{color:#0e4a75}
.out{background:#eaf7ee;border-color:#2f8a4b}.out b{color:#1b5e31}
.hum{background:#fff4e5;border-color:#c46b00}.hum b{color:#8a4a00}
.lbl{position:absolute;font-size:14px;color:#555;font-weight:bold}
svg{position:absolute;left:0;top:0}`;
function arrows(list){return `<svg width="100%" height="100%"><defs><marker id="a" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#444"/></marker></defs>${list.map(([x1,y1,x2,y2])=>`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#444" stroke-width="2" marker-end="url(#a)"/>`).join('')}</svg>`;}
const box=(x,y,w,h,cls,title,body)=>`<div class="box ${cls}" style="left:${x}px;top:${y}px;width:${w}px;height:${h}px"><b>${title}</b>${body}</div>`;
const arch=`<div style="position:relative;width:1200px;height:760px">
${arrows([[200,190,200,236],[200,400,200,446],[370,490,446,250],[370,520,446,520],[870,170,926,170],[860,520,926,520],[660,600,660,636],[1055,450,1055,404]])}
<div class="lbl" style="left:30px;top:15px">NGUỒN DỮ LIỆU</div>
${box(30,40,340,150,'src','Telegram (nguồn mở)','Kênh / nhóm công khai (t.me/s)<br>Nhóm đã tham gia (Telegram API)<br>Gợi ý kênh tương tự, group thảo luận')}
<div class="lbl" style="left:30px;top:215px">THU THẬP</div>
${box(30,240,340,160,'','Bộ thu thập','Backend web (không đăng nhập)<br>Backend API Telethon (phiên đã đăng nhập)<br>Theo dõi dài hạn (watch)<br>Lọc khoảng thời gian, giới hạn số tin')}
${box(30,450,340,140,'','Lưu trữ SQLite','Tin nhắn, nguồn, hồ sơ, lịch sử phiên bản,<br>lượt chạy, kết quả phân tích, audit')}
<div class="lbl" style="left:450px;top:15px">PHÂN TÍCH</div>
${box(450,40,420,260,'','Phân tích nội dung','Chấm điểm heuristic (0–100, 3 mức)<br>Phân loại mô hình Jev (22 nhãn, 6 nhóm)<br>Ảnh: OCR cục bộ + mô tả thị giác<br>Video: khung hình, OCR, Whisper, thị giác')}
${box(450,350,410,250,'','Trinh sát mạng lưới','Cụm nội dung tương tự (SimHash)<br>Đồ thị chuyển tiếp giữa nguồn<br>Tìm nơi khác có cùng tin<br>Chung người vận hành<br>Kiểm tra lượt xem / người theo dõi')}
${box(450,640,420,100,'hum','Con người duyệt','Xác nhận / bác bỏ / chuyển cấp, ghi chú')}
<div class="lbl" style="left:930px;top:15px">KHAI THÁC</div>
${box(930,40,250,360,'out','Dashboard web','Tổng quan, xu hướng<br>Tin nhắn, duyệt tin<br>Lan truyền, nguồn<br>Ảnh / video<br>Nhật ký tác vụ<br>Phân quyền viewer / reviewer / admin')}
${box(930,450,250,290,'out','Đầu ra nghiệp vụ','Hồ sơ vụ việc<br>Gói bằng chứng có kiểm chứng<br>Cảnh báo tin cần duyệt<br>Báo cáo định kỳ<br>Sao lưu mã hoá')}
</div>`;
const steps=[['B1','Xác định mục tiêu','Chủ đề, từ khoá, khoảng thời gian'],['B2','Khám phá nguồn','Tìm theo từ khoá → group thảo luận → kênh tương tự'],['B3','Thu thập','Web / API, lưu SQLite, giới thiệu + người theo dõi, theo dõi dài hạn'],['B4','Phân tích nội dung','Heuristic → OCR ảnh, video → Jev'],['B5','Sàng lọc, ưu tiên','Lọc mức Rủi ro cao / Cần xem xét, xem câu bằng chứng'],['B6','Trinh sát mạng lưới','Cụm nội dung, đồ thị chuyển tiếp, nơi khác có tin, chung người vận hành, lượt xem'],['B7','Con người duyệt','Xác nhận, bác bỏ, chuyển cấp, ghi chú'],['B8','Hồ sơ và báo cáo','Hồ sơ vụ việc, gói bằng chứng, báo cáo, tiếp tục theo dõi']];
let pipe=`<div style="position:relative;width:1200px;height:640px">`;
const pos=(i)=>({x:30+(i%4)*295,y:i<4?60:380});
const arr=[];for(let i=0;i<7;i++){const a=pos(i),b=pos(i+1);if(i===3)arr.push([a.x+120,a.y+200,b.x+120+885,b.y-10]);else if(i<3)arr.push([a.x+250,a.y+100,b.x-5,b.y+100]);else arr.push([a.x-5+0,a.y+100,b.x+255,b.y+100]);}
// row2 goes right-to-left
const p2=(i)=>i<4?pos(i):{x:30+(7-i)*295,y:380};
const arr2=[];for(let i=0;i<7;i++){const a=p2(i),b=p2(i+1);if(i===3)arr2.push([a.x+125,a.y+200,b.x+125,b.y-5]);else if(i<3)arr2.push([a.x+250,a.y+100,b.x-5,b.y+100]);else arr2.push([a.x,a.y+100,b.x+255,b.y+100]);}
pipe+=arrows(arr2);
steps.forEach(([k,t,d],i)=>{const {x,y}=p2(i);pipe+=box(x,y,250,200,i===6?'hum':i===7?'out':i<3?'src':'',`${k}. ${t}`,d);});
pipe+=`<div class="lbl" style="left:30px;top:20px">THU THẬP (B1–B3)</div><div class="lbl" style="left:915px;top:20px">PHÂN TÍCH (B4–B6)</div><div class="lbl" style="left:325px;top:600px">KẾT LUẬN: con người quyết định (B7–B8)</div></div>`;
(async()=>{const b=await chromium.launch({executablePath:process.env.HOME+'/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome'});
const p=await b.newPage({viewport:{width:1200,height:760},deviceScaleFactor:2});
await p.setContent(`<style>${css}</style>${arch}`);await p.screenshot({path:'shots/diagram_arch.png',clip:{x:0,y:0,width:1200,height:760}});
await p.setViewportSize({width:1200,height:640});await p.setContent(`<style>${css}</style>${pipe}`);await p.screenshot({path:'shots/diagram_pipeline.png',clip:{x:0,y:0,width:1200,height:640}});
await b.close();})();
