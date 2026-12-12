import Cocoa
let destination = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory:true)
for (size, scale) in [(16,1),(16,2),(32,1),(32,2),(128,1),(128,2),(256,1),(256,2),(512,1),(512,2)] {
 let pixels=size*scale
 let bitmap=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:pixels,pixelsHigh:pixels,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
 NSGraphicsContext.saveGraphicsState();NSGraphicsContext.current=NSGraphicsContext(bitmapImageRep:bitmap)
 let factor=CGFloat(pixels)/224
 let transform=NSAffineTransform();transform.scale(by:factor);transform.concat()
 NSColor(calibratedRed:0.045,green:0.075,blue:0.10,alpha:1).setFill()
 NSBezierPath(roundedRect:NSRect(x:8,y:8,width:208,height:208),xRadius:43,yRadius:43).fill()
 // Existing AtlasIQ monogram polygon, transformed from the repository SVG.
 let path=NSBezierPath();let points:[NSPoint]=[NSPoint(x:108,y:176),NSPoint(x:168,y:48),NSPoint(x:139.2,y:48),NSPoint(x:108,y:114.56),NSPoint(x:76.8,y:48),NSPoint(x:48,y:48)]
 path.move(to:points[0]);for point in points.dropFirst(){path.line(to:point)};path.close()
 NSColor(calibratedRed:0.914,green:0.667,blue:0.294,alpha:1).setFill();path.fill()
 NSGraphicsContext.restoreGraphicsState()
 let suffix=scale==2 ? "@2x" : ""
 let name="icon_\(size)x\(size)\(suffix).png"
 try bitmap.representation(using:.png,properties:[:])!.write(to:destination.appendingPathComponent(name))
}
