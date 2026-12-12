// Deterministic passive-office raster composition using macOS CoreGraphics.
// Invoked by compose_office_scene.mjs, whose recipe comes from the pinned
// trusted ROOMS/ASSETS modules. No UI automation, actors or live state is drawn.
import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

struct Sprite: Decodable {
    let id: String
    let path: String
    let x: Double
    let y: Double
    let height: Double
}
struct Recipe: Decodable {
    let width: Int
    let height: Int
    let worldWidth: Double
    let background: String
    let items: [Sprite]
}
func loadImage(_ path: String) throws -> CGImage {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw NSError(domain: "AtlasIQScene", code: 1, userInfo: [NSLocalizedDescriptionKey: "Cannot decode a required scene source"])
    }
    return image
}
guard CommandLine.arguments.count == 3 else {
    fputs("Usage: compose_office_scene.swift recipe.json output.jpg\n", stderr)
    exit(2)
}
do {
    let recipe = try JSONDecoder().decode(Recipe.self, from: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))
    guard recipe.width == 1508, recipe.height == 1126, recipe.worldWidth == 1000, recipe.items.count == 18,
          let space = CGColorSpace(name: CGColorSpace.sRGB),
          let context = CGContext(data: nil, width: recipe.width, height: recipe.height,
                                  bitsPerComponent: 8, bytesPerRow: recipe.width * 4,
                                  space: space, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
        throw NSError(domain: "AtlasIQScene", code: 2, userInfo: [NSLocalizedDescriptionKey: "Invalid scene recipe"])
    }
    context.setFillColor(CGColor(gray: 0, alpha: 1))
    context.fill(CGRect(x: 0, y: 0, width: recipe.width, height: recipe.height))
    let background = try loadImage(recipe.background)
    guard background.width == recipe.width, background.height == recipe.height else {
        throw NSError(domain: "AtlasIQScene", code: 3, userInfo: [NSLocalizedDescriptionKey: "Background dimensions changed"])
    }
    context.interpolationQuality = .none
    context.draw(background, in: CGRect(x: 0, y: 0, width: recipe.width, height: recipe.height))
    let scale = Double(recipe.width) / recipe.worldWidth
    for sprite in recipe.items {
        let image = try loadImage(sprite.path)
        let drawHeight = sprite.height * scale
        let drawWidth = drawHeight * Double(image.width) / Double(image.height)
        // Browser feet anchor: left=x%, top=y%, translate(-50%,-100%).
        // Quartz uses a bottom-left origin, so its image bottom is H - top.
        let rectangle = CGRect(x: Double(recipe.width) * sprite.x / 100 - drawWidth / 2,
                               y: Double(recipe.height) * (1 - sprite.y / 100),
                               width: drawWidth, height: drawHeight)
        context.draw(image, in: rectangle)
    }
    guard let image = context.makeImage(),
          let destination = CGImageDestinationCreateWithURL(URL(fileURLWithPath: CommandLine.arguments[2]) as CFURL,
                                                           UTType.jpeg.identifier as CFString, 1, nil) else {
        throw NSError(domain: "AtlasIQScene", code: 4, userInfo: [NSLocalizedDescriptionKey: "Cannot create scene output"])
    }
    CGImageDestinationAddImage(destination, image, [kCGImageDestinationLossyCompressionQuality: 0.94] as CFDictionary)
    guard CGImageDestinationFinalize(destination) else {
        throw NSError(domain: "AtlasIQScene", code: 5, userInfo: [NSLocalizedDescriptionKey: "Cannot finish scene output"])
    }
} catch {
    fputs("Office scene composition failed: \(error.localizedDescription)\n", stderr)
    exit(1)
}
