import QtQuick
Canvas {
    id: icon
    property string kind: ""
    property color ink: "#84dfe8"
    implicitWidth: 22; implicitHeight: 22
    onKindChanged: requestPaint()
    onInkChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onPaint: {
        const c=getContext("2d"); c.reset(); c.scale(width/24,height/24)
        c.strokeStyle=ink; c.fillStyle=ink; c.lineWidth=1.6; c.lineCap="round"; c.lineJoin="round"
        function line(x,y,a,b) { c.beginPath();c.moveTo(x,y);c.lineTo(a,b);c.stroke() }
        function circle(x,y,r) { c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.stroke() }
        switch(kind) {
        case "bulb": c.beginPath();c.arc(12,9,7,Math.PI*.8,Math.PI*2.2);c.lineTo(16,18);c.lineTo(8,18);c.closePath();c.stroke();line(9,21,15,21);line(10,23,14,23);break
        case "mic": c.beginPath();c.roundedRect(9,3,6,12,3,3);c.stroke();c.beginPath();c.arc(12,11,6,0,Math.PI);c.stroke();line(12,17,12,21);line(9,21,15,21);break
        case "screen": c.strokeRect(3,4,18,13);line(12,17,12,21);line(7,21,17,21);break
        case "shield": c.beginPath();c.moveTo(12,2);c.lineTo(21,6);c.lineTo(19,16);c.lineTo(12,22);c.lineTo(5,16);c.lineTo(3,6);c.closePath();c.stroke();line(12,4,12,19);break
        case "home": c.beginPath();c.moveTo(2,11);c.lineTo(12,3);c.lineTo(22,11);c.moveTo(5,10);c.lineTo(5,21);c.lineTo(10,21);c.lineTo(10,15);c.lineTo(14,15);c.lineTo(14,21);c.lineTo(19,21);c.lineTo(19,10);c.stroke();break
        case "chip": c.strokeRect(6,6,12,12);c.strokeRect(9,9,6,6);for(let a=8;a<=16;a+=4){line(a,2,a,6);line(a,18,a,22);line(2,a,6,a);line(18,a,22,a)}break
        case "layers": for(let a=0;a<3;a++){c.beginPath();c.moveTo(3,7+a*5);c.lineTo(12,11+a*5);c.lineTo(21,7+a*5);if(a===0){c.lineTo(12,3);c.closePath()}c.stroke()}break
        case "logs": for(let y=6;y<21;y+=6){circle(4,y,.7);line(9,y,21,y)}break
        case "tasks": c.strokeRect(5,4,15,18);line(9,2,16,2);line(8,12,11,15);line(11,15,17,9);break
        case "settings": circle(12,12,5);circle(12,12,2);for(let a=0;a<8;a++){let t=a*Math.PI/4;line(12+7*Math.cos(t),12+7*Math.sin(t),12+10*Math.cos(t),12+10*Math.sin(t))}break
        case "search": circle(10,10,7);line(15,15,22,22);break
        case "calendar": c.strokeRect(3,5,18,17);line(3,10,21,10);line(7,2,7,7);line(17,2,17,7);for(let x=7;x<=17;x+=5)for(let y=14;y<=18;y+=4)circle(x,y,.5);break
        case "user": circle(12,8,4);c.beginPath();c.arc(12,21,7,Math.PI,Math.PI*2);c.stroke();break
        case "alert": circle(12,12,9);line(12,6,12,13);circle(12,17,.5);break
        case "down": line(5,9,12,16);line(12,16,19,9);break
        case "right": line(9,5,16,12);line(16,12,9,19);break
        case "close": line(6,6,18,18);line(18,6,6,18);break
        case "check": line(4,12,9,17);line(9,17,20,6);break
        case "thumb_up":
        case "thumb_down":
            c.save()
            if (kind === "thumb_down") { c.translate(24, 24); c.rotate(Math.PI) }
            c.strokeRect(3, 10, 4, 10)
            c.beginPath(); c.moveTo(7, 10); c.lineTo(12, 3); c.lineTo(15, 4); c.lineTo(14, 9); c.lineTo(21, 9); c.lineTo(19, 20); c.lineTo(7, 20); c.stroke()
            c.restore(); break
        case "copy": c.strokeRect(8,7,12,14);line(4,17,4,3);line(4,3,16,3);break
        case "globe": circle(12,12,9);line(3,12,21,12);c.beginPath();c.ellipse(12,12,4,9,0,0,Math.PI*2);c.stroke();break
        case "key": circle(8,9,5);line(12,13,21,21);line(18,18,21,15);break
        case "clock": circle(12,12,9);line(12,6,12,12);line(12,12,17,14);break
        case "terminal": c.strokeRect(2,4,20,16);line(6,8,10,12);line(10,12,6,16);line(13,16,18,16);break
        case "send": c.beginPath();c.moveTo(3,3);c.lineTo(22,12);c.lineTo(3,21);c.lineTo(7,12);c.closePath();c.stroke();line(7,12,21,12);break
        case "attach": c.beginPath();c.moveTo(21,11);c.lineTo(11.5,20.5);c.arc(8.5,17.5,4.2,Math.PI*0.25,Math.PI*1.25,false);c.lineTo(15.8,6.2);c.arc(17.8,8.2,2.8,Math.PI*1.25,Math.PI*0.25,false);c.lineTo(10.5,15.5);c.arc(9.5,14.5,1.4,Math.PI*0.25,Math.PI*1.25,false);c.lineTo(15,9);c.stroke();break
        case "file": c.beginPath();c.moveTo(6,3);c.lineTo(14,3);c.lineTo(19,8);c.lineTo(19,21);c.lineTo(6,21);c.closePath();c.stroke();c.beginPath();c.moveTo(14,3);c.lineTo(14,8);c.lineTo(19,8);c.stroke();break
        case "disk": c.beginPath();c.roundedRect(3,5,18,14,3,3);c.stroke();line(3,14,21,14);circle(17,16.5,.9);line(6,16.5,11,16.5);line(7,9,17,9);break
        case "thermometer": c.beginPath();c.roundedRect(9.5,2.5,5,12,2.5,2.5);c.stroke();circle(12,17.5,3.5);line(12,7,12,17.5);circle(12,17.5,1.3);break
        case "driver": c.strokeRect(5,5,14,14);line(9,2,9,5);line(15,2,15,5);line(9,19,9,22);line(15,19,15,22);line(2,9,5,9);line(2,15,5,15);line(19,9,22,9);line(19,15,22,15);line(9,12,11,14);line(11,14,15,10);break
        case "pulse": c.beginPath();c.moveTo(2,12);c.lineTo(6,12);c.lineTo(9,5);c.lineTo(13,19);c.lineTo(16,12);c.lineTo(22,12);c.stroke();break
        case "gauge": c.beginPath();c.arc(12,15,8,Math.PI,Math.PI*2);c.stroke();line(12,15,17,10);circle(12,15,1.5);line(5,19,19,19);break
        case "server": c.beginPath();c.roundedRect(3,4,18,6,2,2);c.stroke();c.beginPath();c.roundedRect(3,14,18,6,2,2);c.stroke();circle(7,7,.8);circle(7,17,.8);line(11,7,17,7);line(11,17,17,17);break
        case "radar": circle(12,12,9);circle(12,12,5);circle(12,12,1.2);line(12,12,18.5,5.5);break
        case "lock": c.beginPath();c.roundedRect(5,11,14,10,2.5,2.5);c.stroke();c.beginPath();c.arc(12,11,4,Math.PI,Math.PI*2);c.stroke();circle(12,15.5,1.1);line(12,16.5,12,18.5);break
        case "app_scan": c.strokeRect(3,3,7,7);c.strokeRect(14,3,7,7);c.strokeRect(3,14,7,7);circle(17.5,17.5,3);line(19.8,19.8,22,22);break
        case "network": circle(12,12,9);line(3,12,21,12);c.beginPath();c.ellipse(12,12,4.2,9,0,0,Math.PI*2);c.stroke();circle(12,12,1.2);break
        case "file_shield": c.beginPath();c.moveTo(12,2.5);c.lineTo(20,6);c.lineTo(18.5,15.5);c.lineTo(12,21.5);c.lineTo(5.5,15.5);c.lineTo(4,6);c.closePath();c.stroke();line(8.5,12,11,14.5);line(11,14.5,16,9.5);break
        case "bug_shield": c.beginPath();c.moveTo(12,2.5);c.lineTo(20,6);c.lineTo(18.5,15.5);c.lineTo(12,21.5);c.lineTo(5.5,15.5);c.lineTo(4,6);c.closePath();c.stroke();line(12,8,12,13);circle(12,16,.7);break
        case "wrench": c.beginPath();c.arc(16.5,7.5,4.2,Math.PI*0.7,Math.PI*2.1);c.stroke();line(13.5,10.5,5,19);circle(5.5,18.5,1.8);break
        case "download": line(12,4,12,15);line(7.6,10.8,12,15.2);line(16.4,10.8,12,15.2);line(5,19.5,19,19.5);break
        case "refresh": c.beginPath();c.arc(12,12,7.5,Math.PI*0.18,Math.PI*1.05);c.stroke();c.beginPath();c.arc(12,12,7.5,Math.PI*1.18,Math.PI*2.05);c.stroke();line(18.4,7.6,19.6,11.4);line(15.8,10.8,19.6,11.4);line(5.6,16.4,4.4,12.6);line(8.2,13.2,4.4,12.6);break
        case "play": c.beginPath();c.moveTo(7,5);c.lineTo(19,12);c.lineTo(7,19);c.closePath();c.stroke();break
        case "edit": c.beginPath();c.moveTo(4,20);c.lineTo(8,19);c.lineTo(19,8);c.lineTo(16,5);c.lineTo(5,16);c.closePath();c.stroke();line(13.5,7.5,16.5,10.5);break
        case "plus": line(12,5,12,19);line(5,12,19,12);break
        case "trash": line(4,7,20,7);c.beginPath();c.moveTo(9,7);c.lineTo(9,4.5);c.lineTo(15,4.5);c.lineTo(15,7);c.stroke();c.beginPath();c.moveTo(6,7);c.lineTo(7,20);c.lineTo(17,20);c.lineTo(18,7);c.stroke();line(10,11,10,16);line(14,11,14,16);break
        case "sliders": line(4,7,20,7);circle(9,7,2);line(4,12,20,12);circle(15,12,2);line(4,17,20,17);circle(11,17,2);break
        case "info": circle(12,12,9);circle(12,8,.6);line(12,11.5,12,16.5);break
        }
    }
}
